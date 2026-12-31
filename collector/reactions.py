"""현지 반응 영상. YOUTUBE_API_KEY가 있으면 실제 영상을 찾고, 없으면 검색 링크만 쓴다."""
import json, os, re, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone

from feeds import clean, open_with_key

PER_RUN = 2   # 검색은 하루 100번까지 무료라서 한 번 실행에 두 건만 새로 찾는다
PRESS = re.compile(r"뉴스|news|noticias|방송|일보|\bTV\b|KBS|MBC|SBS|YTN|JTBC|CNN|BBC|Reuters|\bAP\b", re.I)   # 언론사 채널은 현지인 반응이 아니다


def search(query):
    after = (datetime.now(timezone.utc) - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    q = urllib.parse.urlencode({"part": "snippet", "type": "video", "order": "relevance", "maxResults": 15, "videoDuration": "short",
                                "safeSearch": "strict", "publishedAfter": after, "q": query})
    req = urllib.request.Request("https://www.googleapis.com/youtube/v3/search?" + q,
                                 headers={"X-Goog-Api-Key": os.environ["YOUTUBE_API_KEY"]})
    with open_with_key(req, timeout=20) as r:
        items = json.load(r).get("items", [])
    found = [{"id": i["id"]["videoId"], "title": clean(i["snippet"]["title"], 120), "channel": clean(i["snippet"]["channelTitle"], 60)}
            for i in items if re.fullmatch(r"[\w-]{11}", i.get("id", {}).get("videoId", ""))]
    return [v for v in found if not PRESS.search(v["channel"])][:4]


def attach(stories):
    if not os.environ.get("YOUTUBE_API_KEY"):
        return
    todo = [s for s in stories if s.get("reaction_query") and "videos" not in s]
    for s in todo[:PER_RUN]:
        try:
            s["videos"] = search(s["reaction_query"])
        except Exception as e:  # 영상은 덤이다. 실패해도 뉴스는 나가야 한다
            print(f"::warning::영상 검색 실패 {type(e).__name__}")
