"""언론사 RSS를 읽어 기사 목록으로 바꾼다. 바깥에서 온 내용은 모두 믿지 않는다."""
import hashlib, html, re, time, urllib.error, urllib.parse, urllib.request, urllib.robotparser, zlib
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

KST = timezone(timedelta(hours=9))
MAX_BYTES = 3_000_000
UA = "Mozilla/5.0 (compatible; haru-news/1.0; RSS reader)"


def safe_url(url):
    """https/http 주소만 통과시키고, 나머지(javascript: 등)는 버린다."""
    url = (url or "").strip()
    try:
        p = urllib.parse.urlsplit(url)
        ok = p.scheme in ("http", "https") and p.hostname and not p.username and not p.password
    except ValueError:
        return None
    if not ok or len(url) > 1500 or re.search(r"[\s<>\"'\\\x00-\x1f]", url):
        return None
    return url


def clean(text, limit):
    # 먼저 자른다. 아주 긴 글로 정규식을 느리게 만드는 공격을 막는다.
    text = html.unescape(html.unescape((text or "")[:20000]))[:20000]
    text = re.sub(r"<[^<>]*>", " ", text)
    text = re.sub(r"[\u0000-\u001f\u007f-\u009f\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]", " ", text)
    return re.sub(r"\s+", " ", text).strip()[:limit]


# 기사 앞머리의 '(베이징=연합뉴스) 홍길동 특파원 ='은 내용이 아니다. 기자 이름도 모으지 않는다.
BYLINE = re.compile(r"[\[(][^\[\]()]{1,20}=[^\[\]()]{1,20}[\])]\s*|(?:[가-힣]{2,4}\s?[·,]?\s?){1,3}(?:[가-힣]{1,5}\s?)?(?:기자|특파원|통신원)\s*=\s*|^\s*【[^】]{1,30}】\s*")


def parse_time(raw):
    raw = (raw or "").strip()
    if not raw:
        return None
    dt = None
    try:
        dt = parsedate_to_datetime(raw)
    except (ValueError, TypeError, IndexError):
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00").replace("/", "-"))
        except ValueError:
            m = re.match(r"(\d{4})(\d\d)(\d\d)(\d\d)(\d\d)", raw)
            if m:
                try:
                    dt = datetime(*map(int, m.groups()))
                except ValueError:
                    return None
    if dt is None:
        return None
    # 시간대 표시가 없는 국내 언론사 시각은 한국 시간으로 본다.
    return (dt.replace(tzinfo=KST) if dt.tzinfo is None else dt).astimezone(KST)


# 사진 한 장, 뉴스 목록, 일본어판 기사는 새 소식이 아니라서 거른다.
# 시청자 게시판에는 누구나 글을 쓸 수 있다. 방송사 주소라도 거기 글은 보도가 아니다.
NOT_NEWS = re.compile(r"시청자\s?(게시판|의견|제보)|다시보기|\[오늘의 운세\]|편성표|실시간뉴스\]$|^\[(사진|포토)|주요\s?뉴스$|주요\s?일정|헤드라인|[ぁ-ヿ]")


class HttpsOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.startswith("https://"):
            raise urllib.error.URLError("https가 아닌 곳으로 넘기려 함")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_open = urllib.request.build_opener(HttpsOnly).open


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


# API 키를 실은 요청은 다른 주소로 넘어가지 않는다. 넘어가면 키도 함께 따라간다.
open_with_key = urllib.request.build_opener(NoRedirect).open


def feed_url(feed):
    if "url" in feed:
        return feed["url"]
    # 언론사가 아주 많으면 주소가 길어져 구글이 거절한다. 그때는 주제로만 묻고, 정해 둔 언론사 기사만 골라 쓴다.
    sites = "" if feed.get("wide") else f"({' OR '.join('site:' + d for d in feed['google'])}) "
    place = {"hl": "en-US", "gl": "US", "ceid": "US:en"} if feed.get("lang") == "en" else {"hl": "ko", "gl": "KR", "ceid": "KR:ko"}
    q = urllib.parse.urlencode({"q": f"{sites}{feed.get('topic', '')} {feed.get('range', 'when:1d')}", **place})
    return "https://news.google.com/rss/search?" + q


def parse_feed(raw, outlet, google=None):
    # 0바이트가 있으면 UTF-16 따위로 DTD 검사를 피하려는 글일 수 있다.
    if b"\0" in raw or b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
        raise ValueError("DTD가 있는 XML은 읽지 않음")
    items = []
    for el in ET.fromstring(raw.lstrip()).iter():
        if el.tag.rsplit("}", 1)[-1] not in ("item", "entry"):
            continue
        f, source = {}, ""
        for c in el:
            name = c.tag.rsplit("}", 1)[-1].lower()
            if name == "source":
                source = urllib.parse.urlsplit(c.get("url") or "").hostname or ""
            f.setdefault(name, c.get("href") or "".join(c.itertext()))
        title = clean(f.get("title"), 200)
        if google:
            outlet = next((o for d, o in google.items() if source == d or source.endswith("." + d) or d.endswith("." + source.removeprefix("www."))), None)
            if not outlet:
                continue
            title = re.sub(r"\s+-\s+[^-]{1,30}$", "", title)
        url = safe_url(f.get("link"))
        when = parse_time(f.get("pubdate") or f.get("date") or f.get("published") or f.get("updated"))
        # 여덟 글자가 안 되는 제목은 '날씨', '로그인', '○○○ 기자' 같은 안내 페이지다.
        if not (len(title) >= 8 and url and when) or NOT_NEWS.search(title):
            continue
        # 구글 뉴스의 설명은 제목 반복이라 쓰지 않는다.
        desc = "" if google else BYLINE.sub("", clean(f.get("description") or f.get("summary"), 400)).strip()[:350]
        items.append({"id": article_id(outlet, title), "outlet": outlet,
                      "title": title, "desc": desc, "url": url, "time": when})
    return items


def fetch(feed):
    req = urllib.request.Request(feed_url(feed), headers={"User-Agent": UA, "Accept": "application/rss+xml, application/xml, text/xml, */*"})
    with _open(req, timeout=25) as r:
        raw = r.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("응답이 너무 큼")
    return parse_feed(raw, feed.get("outlet"), feed.get("google"))


def _try(feed):
    try:
        return feed, fetch(feed), None
    except Exception as e:  # 언론사 한 곳의 장애가 전체를 멈추면 안 된다
        return feed, [], e


def article_id(outlet, title):
    return hashlib.sha256((outlet + re.sub(r"\W+", "", title)).encode()).hexdigest()[:16]


def earlier(title, day):
    """이 제목과 비슷한 기사가 두 주보다 더 전에 있었는지 찾아 그 제목들을 준다."""
    words = " ".join(re.findall(r"[가-힣]{2,}|[A-Za-z]{3,}|\d+", title)[:5])
    before = datetime.fromisoformat(day) - timedelta(days=14)
    korean = bool(re.search("[가-힣]", title))
    place = {"hl": "ko", "gl": "KR", "ceid": "KR:ko"} if korean else {"hl": "en-US", "gl": "US", "ceid": "US:en"}
    q = urllib.parse.urlencode({"q": f"{words} before:{before:%Y-%m-%d}", **place})
    req = urllib.request.Request("https://news.google.com/rss/search?" + q, headers={"User-Agent": UA})
    with _open(req, timeout=25) as r:
        raw = r.read(MAX_BYTES)
    if b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
        raise ValueError("DTD가 있는 XML은 읽지 않음")
    found = []
    for i in ET.fromstring(raw).iter("item"):
        when = parse_time(i.findtext("pubDate"))
        if when and when.date() <= before.date():
            found.append(clean(i.findtext("title"), 200))
    return found[:20]


def _get(url, limit=MAX_BYTES):
    """압축된 파일도 정해진 크기까지만 푼다."""
    with _open(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=12) as r:
        raw = r.read(limit + 1)
    if raw[:2] == b"\x1f\x8b":
        raw = zlib.decompressobj(31).decompress(raw, limit + 1)
    if len(raw) > limit:
        raise ValueError("응답이 너무 큼")
    return raw


def parse_sitemap(raw):
    """언론사가 검색엔진에 알려 주는 기사 목록에서 (제목, 작성 시각)과, 목록이 나뉘어 있으면 그 주소들을 준다."""
    if b"\0" in raw or b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
        raise ValueError("DTD가 있는 XML은 읽지 않음")
    root, items, more = ET.fromstring(raw.lstrip()), [], []
    for el in root:
        f = {}
        for c in el.iter():
            f.setdefault(c.tag.rsplit("}", 1)[-1].lower(), "".join(c.itertext()).strip())
        if el.tag.endswith("}sitemap") or el.tag == "sitemap":
            more.append(((parse_time(f.get("lastmod")) or datetime(2000, 1, 1, tzinfo=KST)), f.get("loc", "")))
        elif f.get("title") and f.get("publication_date"):
            when = parse_time(f["publication_date"])
            if when:
                items.append((clean(f["title"], 200), when, "T" in f["publication_date"] or ":" in f["publication_date"]))
    return items, [u for _, u in sorted(more, key=lambda x: x[0], reverse=True)]


def dates_of(domain):
    """언론사가 스스로 공개한 최근 기사 목록(뉴스 사이트맵)을 읽는다. robots.txt가 막은 곳은 읽지 않는다."""
    inside = lambda u: bool(safe_url(u)) and u.startswith("https://") and ("." + urllib.parse.urlsplit(u).hostname).endswith("." + domain.removeprefix("www."))
    robots = urllib.robotparser.RobotFileParser()
    for host in (domain, "www." + domain):
        try:
            text = _get(f"https://{host}/robots.txt", 200_000).decode("utf-8", "replace")
            break
        except urllib.error.URLError:
            if host != domain:
                raise
    robots.parse(text.splitlines())
    news = lambda u: bool(re.search(r"news[-_]?(site)?map|(site)?map[-_/]?.*(news|google|today|latest|recent|daily)|google", u, re.I))
    queue = sorted(dict.fromkeys(robots.site_maps() or []), key=lambda u: not news(u))[:3]
    found, seen = [], set()
    while queue and len(seen) < 5:
        url = queue.pop(0).replace("http://", "https://", 1)
        if url in seen or not inside(url) or not robots.can_fetch("haru-news", url):
            continue
        seen.add(url)
        try:
            items, more = parse_sitemap(_get(url, 8_000_000))
        except (OSError, ValueError, ET.ParseError, zlib.error):
            continue
        found += items
        queue = sorted(more, key=lambda u: not news(u))[:2] + queue
    return found


def group(feed):
    return feed.get("name") or "+".join(feed["google"].values())


def ask_key(feed):
    return group(feed) + " " + feed["range"]


def resting(feed, health, now):
    """유행처럼 자주 바뀌지 않는 것은 몇 시간에 한 번만 물어, 구글이 막는 일을 줄인다."""
    last = health.get(group(feed))
    return bool(feed.get("every") and last and now - datetime.fromisoformat(last) < timedelta(hours=feed["every"]))


def google_range(last_ok, now):
    """구글 뉴스는 한 번에 100건까지만 준다. 마지막 성공 뒤의 기사만 물어 빠지는 기사를 줄인다."""
    if last_ok:
        hours = int((now - datetime.fromisoformat(last_ok)).total_seconds() // 3600) + 2
        if hours < 24:
            return f"when:{hours}h"
    return "when:1d"


def collect(feeds, day=None, health=None, now=None, log=print, pause=2, asked=None, left=None):
    """모든 피드를 읽는다. 한 곳이 실패해도 나머지는 계속하고, 성공 시각을 health에 적는다."""
    if day:      # 지난날은 하루치를 통째로 물어야 하는데 한 번에 100건까지만 주므로 방송사마다, 날짜를 나눠 묻는다
        d = datetime.fromisoformat(day)
        spans = [f"after:{d - timedelta(days=1):%Y-%m-%d} before:{d + timedelta(days=1):%Y-%m-%d}", f"after:{d:%Y-%m-%d} before:{d + timedelta(days=2):%Y-%m-%d}"]
        feeds = [f for f in feeds if "url" in f] + [{**f, "google": g, "range": r} for f in feeds if "google" in f
                 for g in ([f["google"]] if "topic" in f else [{k: v} for k, v in f["google"].items()]) for r in spans]
        # asked에는 이미 물어본 것을 적어, 구글이 막으면 다음 실행에 남은 것만 이어서 묻는다
        asked = {} if asked is None else asked
        feeds = [f for f in feeds if "url" in f or ask_key(f) not in asked]
    now, health = now or datetime.now(KST), {} if health is None else health
    results = []
    with ThreadPoolExecutor(8) as pool:
        results += pool.map(_try, [f for f in feeds if "url" in f])
    # 구글은 몰아서 물으면 막으므로 하나씩 천천히 묻고, 막히면 바로 멈춘다. 다음 실행 때 그만큼 넓게 묻는다.
    blocked = None
    # 가장 오래 못 물은 묶음부터 물어, 막히더라도 늘 같은 방송사만 빠지지 않게 한다.
    key = group
    for f in sorted((f for f in feeds if "google" in f and (day or not resting(f, health, now))), key=lambda f: (bool(f.get("wide")), health.get(key(f), ""))):      # 유행은 방송사 뉴스를 다 물은 뒤에 묻는다
        if blocked:
            results.append((f, [], blocked))
            continue
        f = {**f, "range": f.get("range") or google_range(health.get(key(f)), now)}
        results.append(_try(f))
        err = results[-1][2]
        if isinstance(err, urllib.error.HTTPError) and err.code in (429, 503):
            blocked = err
        elif not err:
            if day:
                asked[ask_key(f)] = 1
            else:
                health[key(f)] = now.isoformat(timespec="minutes")
        time.sleep(pause * 3 if day else pause)
    if left is not None:     # 구글이 막아 아직 못 물은 것
        left += [f for f, _, err in results if err and "google" in f]
    out = {}
    for feed, items, err in results:
        log(f"{len(items):>4}건 {feed.get('outlet') or key(feed)} {feed.get('url') or feed.get('range', '')}"
            + (f"  실패 {type(err).__name__}: {str(err)[:120]}" if err else ""))
        for a in items:
            # 같은 기사가 두 경로로 오면 설명이 있는 쪽을 남긴다.
            if a["id"] not in out or (a["desc"] and not out[a["id"]]["desc"]):
                out[a["id"]] = a
    return sorted(out.values(), key=lambda a: a["time"])
