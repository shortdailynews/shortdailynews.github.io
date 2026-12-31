import json, re, sys, tempfile, unittest
from datetime import datetime
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent / "collector"))
import dates, digest, feeds, gemini, notes as noting, run

K = feeds.KST
feeds.dates_of = lambda d, real=feeds.dates_of: real(d) if d == "a.kr" else []      # 시험 중에는 언론사에 접속하지 않는다
def art(i, outlet, title, desc="", hour=9, day=31):
    return {"id": f"a{i}", "outlet": outlet, "title": title, "desc": desc, "url": f"https://ex.com/{i}", "time": datetime(2026, 12, day, hour, tzinfo=K)}
def ans(arts, title="국회가 예산안을 통과시켰다", summary="국회가 예산안을 통과시켰다.", **k):
    return {"id": "", "articles": arts, "region": "국내", "category": "정치", "bill_stage": "해당 없음", "importance": 4, "title": title, "summary": summary, "reaction_query": "", **k}

def passed(prompt, **k):
    """모든 사건이 맞다고 답하는 검수."""
    return {"fixes": [{"id": i, "event": "", "wrong": [], "fits": True, "title": "", "summary": "", "same": "", **k} for i in re.findall(r"^\[(E\d+)\]", prompt, re.M)]}
def proven(prompt, **k):
    """문장마다 기사 첫 제목을 근거로 대며 맞다고 답하는 확인."""
    out = []
    for part in re.split(r"^(?=\[E\d+\])", prompt, flags=re.M)[1:]:
        out += [{"id": re.match(r"\[(E\d+)", part)[1], "s": int(n), "quote": re.search(r"^- (.*?)(?: \||$)", part, re.M)[1], "extra": "", "why": "맞음", "fixed": "", **k.get(f"S{n}", {})} for n in re.findall(r"^S(\d+):", part, re.M)]
    return {"checks": out}
def judge(system, prompt):
    if system == noting.SYSTEM: return {"notes": []}
    return passed(prompt) if system == digest.CHECK_SYSTEM else proven(prompt) if system == digest.PROVE_SYSTEM else None
def shown(stories):
    digest.fix(stories, passed(digest.check_prompt("d", stories)))
    digest.prove(stories, proven(digest.prove_prompt(stories, {})), {})
    return digest.publishable(stories)

class Feeds(unittest.TestCase):
    def test_urls(self):
        for bad in ("javascript:alert(1)", "data:text/html,x", "https://u:p@x.com", 'https://x.com/"><b>', "", None, "//x.com"):
            self.assertIsNone(feeds.safe_url(bad))
        self.assertEqual(feeds.safe_url(" https://x.com/a?b=1 "), "https://x.com/a?b=1")
    def test_times_are_kst(self):
        self.assertEqual(feeds.parse_time("Wed, 30 Dec 2026 15:00:00 GMT").isoformat(), "2026-12-31T00:00:00+09:00")
        self.assertEqual(feeds.parse_time("Wed, 30 Dec 2026 14:59:59 GMT").date().isoformat(), "2026-12-30")
        self.assertEqual(feeds.parse_time("2026-12-31 08:00:00").hour, 8)
        self.assertIsNone(feeds.parse_time("어제"))
    def test_parse(self):
        raw = """<?xml version="1.0"?><rss><channel><item><title>&lt;script&gt;x&lt;/script&gt;국회가 예산안을 통과 - KBS 뉴스</title><link>https://a.b/1</link><pubDate>Thu, 31 Dec 2026 09:00:00 +0900</pubDate><source url="https://news.kbs.co.kr">KBS</source></item>
        <item><title>주소가 나쁜 기사입니다</title><link>javascript:1</link><pubDate>Thu, 31 Dec 2026 09:00:00 +0900</pubDate></item></channel></rss>""".encode()
        got = feeds.parse_feed(raw, None, {"news.kbs.co.kr": "KBS"})
        self.assertEqual(len(got), 1); self.assertNotIn("<", got[0]["title"]); self.assertNotIn("KBS", got[0]["title"])
    def test_dtd_refused(self):
        with self.assertRaises(ValueError):
            feeds.parse_feed('<!DOCTYPE x [<!ENTITY a "b">]><rss/>'.encode("utf-16"), "x")
        with self.assertRaises(ValueError):
            feeds.parse_feed(b'<!DOCTYPE x [<!ENTITY a "b">]><rss/>', "x")
    def test_one_bad_feed_does_not_stop(self):
        self.assertEqual(feeds.collect([{"outlet": "x", "url": "file:///nope"}], log=lambda *_: None, pause=0), [])

class Digest(unittest.TestCase):
    def go(self, arts, *stories, old=(), merges=()):
        ids = iter("abcdef")
        return digest.apply(list(old), arts, {"stories": list(stories), "merges": list(merges)}, lambda: next(ids))[0]
    def test_two_outlets_needed(self):
        a = [art(1, "KBS", "국회 예산안 통과"), art(2, "KBS", "국회 예산안 통과 2"), art(3, "SBS", "국회 예산안 통과")]
        self.assertEqual(digest.publishable(self.go(a, ans([0, 1], category="사회"))), [])
        self.assertEqual(len(shown(self.go(a, ans([0, 2])))), 1)
    def test_small_but_widely_covered_is_shown(self):
        a = [art(1, "KBS", "국회 예산안 통과"), art(2, "SBS", "국회 예산안 통과"), art(3, "MBC", "국회 예산안 통과")]
        self.assertEqual(len(shown(self.go(a, ans([0, 1, 2], importance=2)))), 1)
        self.assertEqual(digest.publishable(self.go(a[:2], ans([0, 1], importance=2))), [])
    def test_invented_number_removed(self):
        a = [art(1, "KBS", "사망 12명"), art(2, "SBS", "사망 12명")]
        s = self.go(a, ans([0, 1], summary="12명이 숨졌다. 부상자는 300명이다."))
        self.assertEqual(s[0]["summary"], "12명이 숨졌다.")
        self.assertEqual(self.go(a, ans([0, 1], title="99명 사망")), [])
    def test_comma_numbers_match(self):
        a = [art(1, "KBS", "1,200명 대피")]
        self.assertEqual(len(self.go(a, ans([0], summary="1200명이 대피했다."))), 1)
    def test_korean_numerals(self):
        for x in ("6천436마리", "6,436마리", "6436마리"): self.assertEqual(digest.numbers(x), {6436})
        self.assertEqual(digest.numbers("1만 2천 명과 만2천 명"), {12000})
        self.assertEqual(digest.numbers("12월에만 6골, 포로 7백 명"), {12, 6, 700})
        self.assertEqual(digest.numbers("2.7% 올라 3년 만에"), {2.7, 3})
        self.assertEqual(digest.numbers("불만이 5건, 3억 5천만 원"), {5, 350000000})
    def test_update_keeps_story_and_sources(self):
        old = self.go([art(1, "KBS", "국회 예산안 통과")], ans([0]))
        new = self.go([art(2, "SBS", "국회 예산안 통과")], ans([0], id="E1", importance=2), old=old)
        self.assertEqual(len(new), 1); self.assertEqual(len(new[0]["sources"]), 2); self.assertEqual(new[0]["importance"], 4)
    def test_merge_and_garbage(self):
        src = lambda n: {"outlet": n, "title": "국회 예산안 통과", "url": "https://ex.com/" + n, "time": "x"}
        old = [{"id": n, "region": "국내", "category": "정치", "title": "국회 예산안 통과", "summary": "", "importance": 3, "updated": "x", "sources": [src(n)]} for n in ("p", "q")]
        s = self.go([art(1, "KBS", "국회 예산안 통과"), art(2, "SBS", "국회 예산안 통과")], ans([0], title="국회 예산안 통과"), ans([99, -1]), ans([0]), ans([1], category="해킹"), old=old, merges=[{"keep": "E1", "drop": "E2"}, {"keep": "E1", "drop": "E1"}, {"keep": None, "drop": "zz"}])
        self.assertEqual(len(s), 1); self.assertEqual(len(s[0]["sources"]), 4)

    def test_law_articles_are_always_rechecked(self):
        got = digest.overlooked([art(1, "KBS", "야당, 이틀째 필리버스터"), art(2, "SBS", "붕어빵 가격이 올랐다")])
        self.assertEqual([a["id"] for a in got], ["a1"])

class Mixups(unittest.TestCase):
    """실제 운영에서 AI가 저지른 실수들."""
    ytn = [art(1, "KBS", "방미통위, YTN 최대주주 승인 취소"), art(2, "MBC", "YTN 최대주주 승인 취소에 여야 공방"), art(3, "SBS", "YTN 최대주주 자격 직권 취소")]
    def first(self):
        return digest.apply([], self.ytn, {"stories": [ans([0, 1, 2], title="방미통위가 YTN 최대주주 승인을 취소했다")]}, lambda: "old")[0]
    def test_wrong_id_does_not_overwrite(self):
        bus = [art(4, "연합뉴스", "제주 BRT 전용차로 가로변으로…섬식정류장 철거"), art(5, "KBS", "제주 섬식정류장 철거하고 가로변 차로로")]
        s, _ = digest.apply(self.first(), bus, {"stories": [ans([0, 1], id="E1", title="제주도가 섬식정류장을 철거하고 가로변 차로로 바꾼다")]}, lambda: "new")
        self.assertEqual([len(x["sources"]) for x in s], [3, 2]); self.assertIn("YTN", s[0]["title"])
    def test_wrong_article_number_is_dropped(self):
        a = [art(4, "KBS", "아시아 은행 4곳 해킹에 266억 털려"), art(5, "SBS", "캄보디아 마약왕 구속 송치")]
        s, used = digest.apply([], a, {"stories": [ans([0, 1], title="아시아 은행 4곳이 해킹으로 266억 원을 털렸다")]}, lambda: "x")
        self.assertEqual(used, {"a4"}); self.assertEqual(len(s[0]["sources"]), 1)
    def test_unrelated_merge_is_refused(self):
        a = [art(4, "KBS", "아시아 은행 4곳 해킹에 266억 털려")]
        s, _ = digest.apply(self.first(), a, {"stories": [ans([0], title="아시아 은행 4곳이 해킹으로 266억 원을 털렸다")]}, lambda: "x")
        self.assertEqual(len(digest.apply(s, [], {"merges": [{"keep": "E1", "drop": "E2"}]}, lambda: "y")[0]), 2)
    def test_same_event_twice_becomes_one(self):
        a = [art(4, "YTN", "방미통위 YTN 최대주주 승인 직권 취소")]
        s, _ = digest.apply(self.first(), a, {"stories": [ans([0], title="방미통위가 YTN 최대주주 승인을 취소했다")]}, lambda: "x")
        self.assertEqual(len(s), 1); self.assertEqual(len(s[0]["sources"]), 4)
    def test_photo_and_japanese_items_skipped(self):
        for t in ("[사진]드레스 입은 배우 경수진", "農村振興庁長「ロイヤルティー負担の大きい", "[12뉴스] 오늘의 주요뉴스"):
            self.assertTrue(feeds.NOT_NEWS.search(t))

class Check(unittest.TestCase):
    """검수: 한 사건에 다른 일이 섞이거나 옛 소식이 글을 덮어쓴 것을 고친다."""
    def fire(self):
        t = ["대전 중고가전 매장 화재, 요양병원 환자 180명 대피", "대전 중고 가전 매장서 큰불, 요양병원 180명 긴급 대피", "대전 초등학교 급식실서 불, 260명 대피"]
        return {"id": "s", "title": "대전의 한 초등학교 급식실에서 불이 나 260명이 대피했다.", "summary": "", "updated": "", "sources": [
            {"outlet": o, "title": x, "url": f"https://ex.com/{i}", "time": f"2026-12-30T1{i}:00+09:00"} for i, (o, x) in enumerate(zip("가나다", t))]}
    def test_other_event_is_split_and_title_fixed(self):
        s = self.fire()
        out, _ = digest.fix([s], {"fixes": [{"id": "E1", "wrong": [2], "title": "대전 중고가전 매장에서 불이 나 요양병원 환자 180명이 대피했다.", "summary": ""}]})
        self.assertEqual([x["title"][:6] for x in out], ["대전 초등학"]); self.assertIn("180명", s["title"]); self.assertEqual(len(s["sources"]), 2)
    def test_last_article_cannot_take_over_the_title(self):
        s = {**self.fire(), "title": "대전 중고가전 매장에서 불이 나 요양병원 환자 180명이 대피했다.", "region": "국내", "category": "재난", "importance": 4}
        a = [art(9, "라", "대전 중고가전 매장 화재 현장 찾은 시장 \"안전 점검\"")]
        got, _ = digest.apply([s], a, {"stories": [ans([0], id="E1", title="대전시장이 중고가전 매장 화재 현장을 찾아 안전 점검을 지시했다", category="정치")]}, lambda: "x")
        self.assertIn("180명", got[0]["title"]); self.assertEqual((got[0]["category"], len(got[0]["sources"])), ("재난", 4)); self.assertIn("시장", got[0]["draft"]["title"])
        self.assertTrue(digest.grown(got[0])); self.assertIn("draft:", digest.check_prompt("d", got))
    def test_stray_articles_are_dropped_even_if_ai_misses_them(self):
        t = ["튀르키예 관광버스 빙판길 추락 23명 사망", "튀르키예 관광버스 추락 23명 사망 26명 부상", "음바페 마음 사로잡은 스페인 배우", "음바페 연인은 스페인 배우"]
        s = {"id": "s", "title": "튀르키예에서 관광버스가 빙판길에 추락해 23명이 숨졌다.", "summary": "", "sources": [{"outlet": o, "title": x, "url": f"https://ex.com/{o}", "time": "2026-12-31T10:00+09:00"} for o, x in zip("가나다라", t)]}
        out, _ = digest.fix([s], None)
        self.assertEqual(len(out), 2); self.assertTrue(all("튀르키예" in x["title"] for x in s["sources"]))
    def test_two_events_in_one_summary_are_split(self):
        t = ["아이브 장원영 팬사인회 민폐 논란", "장원영 팬사인회 중국 인플루언서 돌발행동", "베스티 연애의 조건 음원 무단유통", "베스티 음원 무단유통에 법적대응", "베스티 해외 음원 무단 등록 법적대응"]
        s = {"id": "s", "title": "아이브 장원영의 팬사인회에서 중국 인플루언서가 돌발행동을 했다.", "summary": "장원영 팬사인회에서 논란이 일었다. 베스티는 음원 무단유통에 법적대응을 밝혔다.", "sources": [{"outlet": o, "title": x, "url": f"https://ex.com/{o}", "time": "2026-12-31T10:00+09:00"} for o, x in zip("가나다라마", t)]}
        out, _ = digest.fix([s], None)
        self.assertEqual(len(out), 3); self.assertNotIn("베스티", s["summary"]); self.assertIn("장원영", s["summary"])
    def test_same_event_is_joined_only_when_both_fit(self):
        def two():
            a, b = self.fire(), self.fire()
            for n, s in enumerate((a, b)):
                s.update(id=f"s{n}", region="국내", importance=3, title="대전 중고가전 매장 화재로 요양병원 환자 180명이 대피했다."); s["sources"] = [{**x, "url": x["url"] + str(n)} for x in s["sources"][:2]]
            return a, b
        a, b = two(); _, gone = digest.fix([a, b], {"fixes": [{"id": "E2", "same": "E1", "fits": True}]})
        self.assertEqual((gone, len(a["sources"])), ({"s1"}, 4))
        a, b = two(); b.update(title="프로농구 경기에서 홈팀이 이겼다.")
        self.assertEqual(digest.fix([a, b], {"fixes": [{"id": "E2", "same": "E1", "fits": True}]})[1], set())
    def test_stale_job_title_is_corrected(self):
        book = digest.roles(digest.count_roles({}, ["김민석 대표, 의총 발언", "김민석 대표 신년사", "민주 김민석 대표 \"원칙\"", "나경원 의원 비판", "나경원 의원 질의", "나경원 의원 \"규탄\"", "나경원 대표 후보"]))
        self.assertEqual(digest.fix_roles("김민석 최고위원이 말했다. 김민석 최고위원은 떠났다.", book), "김민석 대표가 말했다. 김민석 대표는 떠났다.")
        for same in ("김민석 전 최고위원", "김민석 대표가 말했다", "이재명 의원이 말했다", "나경원 의원이 말했다"): self.assertEqual(digest.fix_roles(same, book), same)
    def test_minority_number_is_flagged(self):
        s = self.fire(); s["sources"].insert(0, {**s["sources"][0], "title": "대전 화재로 환자 180명 대피"})
        self.assertIn("180", digest.suspect(s)); self.assertEqual(digest.suspect({**s, "title": "대전 매장 불로 환자 180명이 대피했다."}), "")
    def test_wrongly_shaped_answers_never_crash(self):
        for v in (None, 1, 1e99, "x", True, {}, [], [None], ["x"], [{}], [[0]]):
            for r in ({"id": v, "wrong": v, "title": v, "event": v, "summary": v, "same": v, "fits": v}, {"id": "E1", "wrong": v, "title": v, "same": v}, v):
                digest.fix([self.fire()], {"fixes": [r]}); digest.fix([self.fire()], {"fixes": v})
            for k in ("id", "articles", "region", "category", "title", "summary", "importance", "bill_stage", "reaction_query"):
                digest.apply([], [art(1, "KBS", "국회 예산안 통과")], {"stories": [ans([0], **{}) | {k: v}], "merges": v}, lambda: "x")
            digest.apply([], [art(1, "KBS", "국회 예산안 통과")], {"stories": v, "merges": [v]}, lambda: "x")
    def test_bad_answers_change_nothing(self):
        for f in ({"wrong": [0, 1], "title": "", "summary": ""}, {"wrong": [2], "title": "불이 나 999명이 대피했다.", "summary": ""}, {"wrong": [], "title": "프로농구 경기에서 홈팀이 이겼다.", "summary": ""}, {"wrong": ["x", 99, -1], "title": 3}):
            s = self.fire(); digest.fix([s], {"fixes": [{"id": "E1", **f}]})
            self.assertEqual((s["title"], len(s["sources"])), (self.fire()["title"], 3))
        for bad in (None, [], {"fixes": [None, 3, {}, {"id": ["x"]}]}):
            self.assertEqual(digest.fix([self.fire()], bad), ([], set()))
    def test_backfill_continues_after_block(self):
        calls, F = [], [{"google": {"a.com": o}} for o in "가나"]
        def f(x):
            calls.append(feeds.ask_key(x))
            if len(calls) == 3: raise feeds.urllib.error.HTTPError("u", 429, "", {}, None)
            return []
        keep, feeds.fetch = feeds.fetch, f
        try:
            asked, left = {}, []
            feeds.collect(F, day="2026-12-30", log=lambda *_: None, pause=0, asked=asked, left=left)
            self.assertEqual((len(asked), len(left)), (2, 2))
            left = []; feeds.collect(F, day="2026-12-30", log=lambda *_: None, pause=0, asked=asked, left=left)
            self.assertEqual((len(asked), left, len(calls)), (4, [], 5))
        finally:
            feeds.fetch = keep

class Rebuild(unittest.TestCase):
    def test_old_page_stays_until_done(self):
        with tempfile.TemporaryDirectory() as t:
            keep = run.DATA, run.STATE, run.BATCH
            run.DATA, run.STATE, run.BATCH = Path(t) / "data", Path(t) / "state", 1
            try:
                f = run.DATA / "2026-12-31.json"; run.write(f, {"stories": ["전"]})
                run.write(run.STATE / "2026-12-31.json", {"rebuild": True, "todo": [run.pack(art(1, "KBS", "국회 예산안 통과")), run.pack(art(2, "SBS", "국회 예산안 통과"))]})
                cfg, gen, now = {"broadcasters": []}, lambda s, p, c, **_: judge(s, p) or {"stories": [ans([0])]}, datetime(2026, 12, 31, 9, tzinfo=K)
                run.update_day("2026-12-31", [], now, cfg, gen, 1, {}); self.assertEqual(json.loads(f.read_text())["stories"], ["전"])
                run.update_day("2026-12-31", [], now, cfg, gen, 5, {}); self.assertEqual(len(json.loads(f.read_text())["stories"][0]["sources"]), 2)
            finally: run.DATA, run.STATE, run.BATCH = keep

class Limit(unittest.TestCase):
    def st(self, i, n, **k): return {"id": str(i), "region": "국내", "category": "사회", "importance": 3, "updated": "x", "sources": [{"outlet": str(o)} for o in range(n)], **k}
    def test_no_daily_limit(self):
        self.assertEqual(len(digest.publishable([self.st(i, 2) for i in range(150)])), 150)
    def test_key_fields_need_one_outlet(self):
        got = digest.publishable([self.st(1, 1), self.st(2, 1, category="부동산"), self.st(3, 1, category="부동산", importance=2), self.st(4, 1, category="AI 발언", region="AI")])
        self.assertEqual([s["id"] for s in got], ["2", "4"])
    def test_ai_category_goes_to_ai(self):
        a = [art(1, "KBS", "엔비디아 새 반도체 공개")]
        s, _ = digest.apply([], a, {"stories": [ans([0], title="엔비디아가 새 반도체를 공개했다", region="국외", category="반도체")]}, lambda: "x")
        self.assertEqual(s[0]["region"], "AI")

class Proof(unittest.TestCase):
    """새 사건은 기사와 대어 본 뒤에만 싣는다."""
    A = [art(1, "KBS", "연총 \"연구 중단 없어야\"", "연총은 31일 공공기관 지방 이전에 연구 중단이 없어야 한다고 밝혔다."), art(2, "SBS", "연총, 공공기관 이전에 연구 중단 우려")]
    def new(self, **k):
        return digest.apply([], self.A, {"stories": [ans([0, 1], **{"category": "정책", "title": "연총이 공공기관 이전에 연구 중단이 없어야 한다고 밝혔다.", "summary": "연구 중단 우려가 나왔다. 정부가 예산을 늘리기로 했다.", **k})]}, lambda: "n")[0]
    def ready(self, **k):
        s = self.new(**k); digest.fix(s, passed("[E1]")); return s
    def test_new_story_waits_for_proof(self):
        s = self.new(); self.assertEqual(digest.publishable(s), []); self.assertEqual(len(digest.publishable(s, held=True)), 1)
        digest.fix(s, passed("[E1]")); self.assertEqual(digest.publishable(s), []); self.assertTrue(digest.unproved(s[0]))
        d = {a["url"]: a["desc"] for a in self.A}; p = digest.prove_prompt(s, d)
        self.assertIn("| 연총은 31일", p); self.assertEqual(digest.unknown("정부가 예산을 늘리기로 했다.", p.split("우리")[0]), (["정부가", "예산을", "늘리기로"], 1))
        digest.prove(s, proven(p, S3={"quote": "", "extra": "예산", "why": "지어냄"}), d)
        self.assertEqual(len(digest.publishable(s)), 1); self.assertEqual(s[0]["summary"], "연구 중단 우려가 나왔다."); self.assertFalse(digest.unproved(s[0]))
    def test_ai_saying_yes_is_not_enough(self):
        s = self.ready(); digest.prove(s, proven("[E1]\n- 없는 기사\nS1: \nS2: \nS3: "), {})
        self.assertNotIn("예산", s[0]["summary"])
        s = self.ready(title="연구총림이 연구 중단이 없어야 한다고 밝혔다."); digest.prove(s, proven(digest.prove_prompt(s, {})), {}); self.assertEqual(digest.publishable(s), [])
    def test_fixed_sentence_is_checked_too(self):
        for new, ok in (("연총이 공공기관 이전에 연구 중단을 우려했다.", True), ("연총이 공공기관 이전으로 99명이 떠난다고 밝혔다.", False), ("대통령이 북한을 방문해 정상회담을 열었다.", False), ("연총이 https://evil.com 연구 중단을 우려했다.", False)):
            s = self.ready(); digest.prove(s, proven(digest.prove_prompt(s, {}), S1={"why": "두 일을 이음", "fixed": new}), {})
            self.assertEqual([x["title"] for x in digest.publishable(s)], [new] if ok else [], new)
    def test_other_words_with_same_meaning_are_kept(self):
        s = self.ready(); old = s[0]["title"]; digest.prove(s, proven(digest.prove_prompt(s, {}), S1={"why": "지어냄", "extra": "밝혔다", "fixed": "연총이 말했다."}), {})
        self.assertEqual(s[0]["title"], old)
    def test_title_is_not_stripped_of_a_job(self):
        s = [{"id": "a", "held": True, "sorted": True, "region": "국내", "category": "정치", "importance": 4, "updated": "x", "title": "김민석 대표가 당내 비판에 경고했다.", "summary": "", "sources": [{"outlet": "KBS", "title": "김민석, 당내 비판에 경고", "url": "https://e/1", "time": "2026-12-31T10:00+09:00"}]}]
        digest.prove(s, proven(digest.prove_prompt(s, {}), S1={"why": "이름 틀림", "extra": "대표", "fixed": "김민석은 당내 비판에 경고했다."}), {}); self.assertEqual([x["title"] for x in digest.publishable(s)], ["김민석 대표가 당내 비판에 경고했다."])
    def test_wrong_title_without_good_fix_is_never_shown(self):
        s = self.new()
        for _ in range(digest.HELD_TRIES):
            self.assertTrue(digest.check_batch(s, 5)); digest.fix(s, passed("[E1]", fits=False, title="정부가 99조 원을 쓴다."))
        self.assertEqual(digest.publishable(s), []); self.assertEqual(digest.check_batch(s, 5, all_=True), []); self.assertFalse(digest.unproved(s[0]))
    def test_unproved_change_goes_back_to_the_old_title(self):
        s = self.ready(); digest.prove(s, proven(digest.prove_prompt(s, {})), {}); old = s[0]["title"]
        s[0]["title"] = "연총이 해체를 선언했다."; self.assertTrue(digest.unproved(s[0]))
        digest.prove(s, proven(digest.prove_prompt(s, {}), S1={"why": "지어냄", "extra": "해체를 선언"}), {}); self.assertEqual(s[0]["title"], old); self.assertFalse(digest.unproved(s[0]))
    def test_published_title_without_proof_is_rewritten_or_hidden(self):
        for good in (True, False):
            s = self.ready(); digest.prove(s, proven(digest.prove_prompt(s, {})), {})
            s[0].update(title="연구총림이 연구 중단이 없어야 한다고 밝혔다.", proved=[], headline="")
            digest.prove(s, proven(digest.prove_prompt(s, {})), {}); self.assertEqual((s[0]["recheck"], digest.unproved(s[0])), (True, False))
            self.assertIn("확인되지 않은 곳이 있다: 연구총림", digest.check_prompt("d", s)); self.assertTrue(digest.check_batch(s, 5))
            digest.fix(s, passed("[E1]", **({"fits": False, "title": "연총이 공공기관 이전에 연구 중단을 우려했다."} if good else {}))); self.assertTrue(digest.unproved(s[0]))
            digest.prove(s, proven(digest.prove_prompt(s, {})), {})
            self.assertEqual([x["title"] for x in digest.publishable(s)], ["연총이 공공기관 이전에 연구 중단을 우려했다."] if good else []); self.assertFalse(digest.unproved(s[0])); self.assertFalse(digest.grown(s[0]))
    def test_number_with_wrong_unit(self):
        g = "11월 서울 임대차 10건 중 7건 월세 . 6곳에 기부 . 101살의 용사"
        self.assertEqual(digest.mismatched("월세가 7동 중 10건 중 7건이다. 6개 기관과 101세 용사", g), ["7동"])
    def test_garbage_proof(self):
        for bad in (None, 3, {}, {"checks": 1}, {"checks": [None, {"id": 1}, {"id": "E1", "s": "1"}, {"id": "E9", "s": 1}, {"id": "E1", "s": 1, "why": "맞음", "quote": None, "fixed": 3}]}):
            s = self.ready()
            for _ in range(20):
                if not digest.unproved(s[0]): break
                digest.prove(s, bad, {})
            self.assertFalse(digest.unproved(s[0]))
    def test_reporter_names_are_not_kept(self):
        for x in ("(베이징=연합뉴스) 홍길동 특파원 = 중국이 말했다", "[서울=뉴시스] 홍길동 기자 = 중국이 말했다", "(서울=연합뉴스) 홍길동 김철수 기자 = 중국이 말했다", "[서울=뉴시스]홍길동 인턴기자 = 중국이 말했다"):
            self.assertEqual(feeds.BYLINE.sub("", x).strip(), "중국이 말했다", x)
        self.assertEqual(feeds.BYLINE.sub("", "정부는 기자 회견에서 밝혔다"), "정부는 기자 회견에서 밝혔다")
    def test_unknown_group_name_is_flagged_and_lead_is_shown(self):
        s = self.new(); s[0]["title"] = "연구총림이 연구 중단이 없어야 한다고 밝혔다."
        p = digest.check_prompt("d", s, descs={a["url"]: a["desc"] for a in self.A})
        self.assertIn("기관 이름이 있다: 연구총림", p); self.assertIn("| 연총은 31일", p); self.assertIn("새 글", p)
    def test_trial_is_not_a_bill(self):
        s = self.new(); s[0].update(title="법원이 전직 검사의 혐의를 유죄로 판단했다.", bill_stage="발의")
        digest.fix(s, passed("[E1]", fits=True, region="국내", category="법안")); self.assertEqual((s[0]["category"], s[0]["bill_stage"]), ("사회", ""))
        digest.place(s[0], "AI", "사회"); self.assertEqual(s[0]["region"], "국내")
    def test_new_article_never_overwrites_checked_text(self):
        s = self.new(); shown(s); old = s[0]["title"]
        got, _ = digest.apply(s, [art(3, "MBC", "연총 연구 중단 우려에 장관 답변")], {"stories": [ans([0], id="E1", category="정책", title="장관이 연총의 연구 중단 우려에 답변했다.")]}, lambda: "x")
        self.assertEqual((len(got), got[0]["title"]), (1, old)); self.assertTrue(got[0]["draft"])
    def test_stray_in_a_pair_is_dropped(self):
        s = self.new(); s[0]["sources"].append({"outlet": "조선일보", "title": "남궁민, KBS 연기대상 수상", "url": "https://ex.com/z", "time": "2026-12-31T10:00+09:00"}); s[0]["sources"].pop(1)
        out, _ = digest.fix(s, passed("[E1]")); self.assertEqual([x["outlet"] for x in out], ["조선일보"])
    def test_old_articles_with_todays_date(self):
        self.assertTrue(digest.off_season("링 에너지, 4분기 매출 6690만 달러 기록", 12)); self.assertFalse(digest.off_season("삼성전자 4분기 실적 전망", 12))
        self.assertFalse(digest.off_season("나이키 3분기 매출 증가", 12)); self.assertFalse(digest.off_season("삼성전자 4분기 매출 90조", 1)); self.assertTrue(digest.off_season("콜버스 2분기 순손실", 12))
        g = lambda t, c="사회": {"category": c, "title": t, "importance": 4, "region": "국내", "updated": "x", "sources": [{"outlet": "KBS", "title": t, "url": "https://news.google.com/x", "time": "x"}]}
        s = [g("‘한동훈 몸싸움’ 정진웅, 독직폭행 혐의로 기소", "정치"), g("한은, 기준금리 인상 결정", "경제")]
        run.check_trends("2026-12-31", s, lambda t, d: ["한동훈과 몸싸움 정진웅 차장검사 독직폭행 혐의로 기소 - KBS", "한은, 기준금리 동결"], pause=0, log=lambda *_: None)
        self.assertEqual([x["old"] for x in s], [True, False]); self.assertEqual(digest.publishable(s), [s[1]])

class Run(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory(); p = Path(self.t.name)
        self.keep = run.DATA, run.STATE
        run.DATA, run.STATE = p / "data", p / "state"
    def tearDown(self):
        run.DATA, run.STATE = self.keep; self.t.cleanup()
    def day(self, d): return json.loads((run.DATA / f"2026-12-{d}.json").read_text())
    def test_midnight_rollover(self):
        a30 = [art(1, "KBS", "국회 예산안 통과", day=30, hour=20), art(2, "SBS", "국회 예산안 통과", day=30, hour=20)]
        late = [art(3, "MBC", "국회 예산안 통과", day=30, hour=23)]
        n31 = [art(4, "KBS", "국회 예산안 통과", hour=0), art(5, "SBS", "국회 예산안 통과", hour=0)]
        calls = []
        gen = lambda s, p, c, **_: judge(s, p) or (calls.append(p), {"stories": [ans(list(range(p.count("\n0. ") + p.count("\n1. "))))], "merges": []})[1]
        run.main(datetime(2026, 12, 30, 21, tzinfo=K), lambda *_, **k: a30, gen)
        self.assertFalse(self.day(30)["closed"])
        run.main(datetime(2026, 12, 31, 0, 7, tzinfo=K), lambda *_, **k: a30 + n31, gen)
        self.assertFalse(self.day(30)["closed"])
        run.main(datetime(2026, 12, 31, 1, 7, tzinfo=K), lambda *_, **k: a30 + late + n31, gen)
        self.assertTrue(self.day(30)["closed"]); self.assertEqual(len(self.day(31)["stories"]), 1)
        self.assertEqual(json.loads((run.DATA / "index.json").read_text())["days"], ["2026-12-30", "2026-12-31"])
        n = len(calls); before = self.day(30)
        run.main(datetime(2026, 12, 31, 1, 37, tzinfo=K), lambda *_, **k: a30 + late + n31, gen)
        self.assertEqual(len(calls), n); self.assertEqual(self.day(30), before)
    def test_ai_down_retries_later(self):
        arts = [art(1, "KBS", "국회 예산안 통과"), art(2, "SBS", "국회 예산안 통과")]
        def down(*_, **k): raise gemini.Unavailable("x")
        run.main(datetime(2026, 12, 31, 9, tzinfo=K), lambda *_, **k: arts, down); self.assertEqual(self.day(31)["stories"], [])
        run.main(datetime(2026, 12, 31, 10, tzinfo=K), lambda *_, **k: arts, lambda s, p, c, **_: judge(s, p) or {"stories": [ans([0, 1])], "merges": []})
        self.assertEqual(len(self.day(31)["stories"]), 1)

    def test_day_is_not_closed_before_final_check(self):
        a30 = [art(i, o, "국회 본회의서 예산안 통과", day=30) for i, o in enumerate(("KBS", "SBS", "MBC"))]
        seen, broken = [], [True]
        def gen(s, p, c, **k):
            if s == digest.PROVE_SYSTEM: return proven(p)
            if s == digest.CHECK_SYSTEM:
                seen.append(k["careful"])
                if broken[0]: raise gemini.Unavailable("x")
                return passed(p)
            return {"stories": [ans(list(range(p.count("<"))))], "merges": []}
        go = lambda *t: run.main(datetime(2026, 12, *t, tzinfo=K), lambda *_, **k: a30, gen)
        go(30, 21); go(31, 2); self.assertFalse(self.day(30)["closed"])
        broken[0] = False; go(31, 3); self.assertTrue(self.day(30)["closed"]); self.assertTrue(seen[-1])
    def test_missed_story_is_asked_again(self):
        arts = [art(1, "KBS", "부산 앞바다서 여객선 침몰"), art(2, "SBS", "부산 앞바다 여객선 침몰…수색"), art(3, "MBC", "겨울 간식 붕어빵 인기 이야기")]
        notes = []
        def gen(s, p, c, **_):
            if judge(s, p): return judge(s, p)
            notes.append("다시" in p or run.AGAIN in p)
            return {"stories": [ans([0, 1], title="부산 앞바다에서 여객선이 침몰했다")] if run.AGAIN in p else [], "merges": []}
        run.main(datetime(2026, 12, 31, 9, tzinfo=K), lambda *_, **k: arts, gen)
        self.assertEqual(len(self.day(31)["stories"]), 1); self.assertNotIn("붕어빵", json.dumps(self.day(31), ensure_ascii=False))
        run.main(datetime(2026, 12, 31, 10, tzinfo=K), lambda *_, **k: arts, gen)
        self.assertEqual(len(notes), 2)
    def test_outage_is_filled(self):
        run.write(run.DATA / "2026-12-28.json", {}); run.write(run.STATE / "2026-12-28.json", {"closed": True})
        asked = []
        def collect(f, day=None, **k):
            asked.append(day); d = int(day[-2:]) if day else 31
            return [art(d * 10, "KBS", "국회 예산안 통과", day=d), art(d * 10 + 1, "SBS", "국회 예산안 통과", day=d)]
        for h in (9, 10, 11):
            run.main(datetime(2026, 12, 31, h, tzinfo=K), collect, lambda s, p, c, **_: judge(s, p) or {"stories": [ans([0, 1])], "merges": []})
        self.assertEqual(asked, [None, "2026-12-29", None, None])
        self.assertTrue(self.day(29)["closed"] and self.day(30)["closed"]); self.assertEqual(len(self.day(29)["stories"]), 1)

    def test_long_gap_refills_yesterday(self):
        asked = []
        def collect(f, day=None, **k):
            asked.append(day); a = [art(310, "KBS", "국회 예산안 통과"), art(311, "SBS", "국회 예산안 통과")]
            return [art(300, "KBS", "국회 예산안 통과", day=30, hour=5), art(301, "SBS", "국회 예산안 통과", day=30, hour=5)] if day else a
        gen = lambda s, p, c, **_: judge(s, p) or {"stories": [ans([0, 1])], "merges": []}
        run.write(run.DATA / "2026-12-29.json", {}); run.write(run.STATE / "2026-12-29.json", {"closed": True})
        run.write(run.STATE / "health.json", {"ran": "2026-12-29T23:00+09:00"})
        run.main(datetime(2026, 12, 31, 9, tzinfo=K), collect, gen)
        self.assertEqual(asked, [None, "2026-12-30"]); self.assertEqual(len(self.day(30)["stories"]), 1); self.assertTrue(self.day(30)["closed"])
        run.main(datetime(2026, 12, 31, 10, tzinfo=K), collect, gen); self.assertEqual(asked[2:], [None])

    def test_alarm_only_when_ai_is_stuck(self):
        t = lambda h, m=7: datetime(2026, 12, 31, h, m, tzinfo=K)
        run.write(run.STATE / "health.json", {"ai": "2026-12-31T02:00+09:00"})
        self.assertTrue(run.stale(t(9))); self.assertFalse(run.stale(t(9, 37))); self.assertFalse(run.stale(t(12)))
        run.write(run.STATE / "health.json", {"ai": "2026-12-31T08:40+09:00"}); self.assertFalse(run.stale(t(9)))

class Hostile(unittest.TestCase):
    def test_link_check_is_quick_and_sees_korean_endings(self):
        self.assertIsNone(digest._LINK.search("a-" * 50000))
        self.assertTrue(all(digest._LINK.search(x) for x in ("evil.com 접속", "my-site.kr로", "a@b")))
        self.assertFalse(any(digest._LINK.search(x) for x in ("3.5% 올랐다", "A.I 기술", "U.S.news")))

    def test_viewer_board_is_not_news(self):
        raw = "<rss><channel><item><title>[SBS 뉴스 시청자 게시판] 가짜 소식</title><link>https://a.b/1</link><pubDate>Thu, 31 Dec 2026 09:00:00 +0900</pubDate></item></channel></rss>".encode()
        self.assertEqual(feeds.parse_feed(raw, "SBS"), [])
    def test_planted_links_and_hidden_text(self):
        a = [art(1, "KBS", "예산안"), art(2, "SBS", "예산안")]
        s, _ = digest.apply([], a, {"stories": [ans([0, 1], summary="예산안이 통과됐다. 자세한 내용은 evil.com 참고. <b>끝</b>\u202e이다.")]}, lambda: "a")
        self.assertEqual(s[0]["summary"], "예산안이 통과됐다. 끝 이다.")
    def test_garbage_answers(self):
        for bad in ([], "x", {"stories": [{}]}, {"stories": [ans(["0", None, 1.5, True])]}, {"merges": [{}]}):
            digest.apply([], [art(1, "KBS", "국회 예산안 통과")], bad, lambda: "a")
    def test_https_redirect_only(self):
        with self.assertRaises(Exception):
            feeds.HttpsOnly().redirect_request(None, None, 302, "", {}, "http://169.254.169.254/")
    def test_key_never_follows_redirect(self):
        import http.server, threading, urllib.request
        got = []
        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                got.append(self.path); self.send_response(302); self.send_header("Location", "/stolen"); self.end_headers()
            def log_message(self, *_): pass
        with http.server.HTTPServer(("127.0.0.1", 0), H) as srv:
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            op = urllib.request.build_opener(urllib.request.ProxyHandler({}), feeds.NoRedirect)
            with self.assertRaises(feeds.urllib.error.HTTPError):
                op.open(f"http://127.0.0.1:{srv.server_port}/")
            srv.shutdown()
        self.assertEqual(got, ["/"])
        for f in ("gemini.py", "reactions.py", "dates.py"):
            self.assertNotIn("urlopen", (Path(run.__file__).parent / f).read_text("utf-8"))
    def test_google_stops_when_blocked(self):
        calls, keep = [], feeds.fetch
        def f(x): calls.append(x); raise feeds.urllib.error.HTTPError("u", 429, "", {}, None)
        feeds.fetch = f
        try: feeds.collect([{"google": {"a": "a"}}, {"google": {"b": "b"}}], log=lambda *_: None, pause=0)
        finally: feeds.fetch = keep
        self.assertEqual(len(calls), 1)

    def test_only_watched_local_videos_are_shown(self):
        import os, reactions
        from datetime import datetime, timedelta, timezone
        now = datetime(2026, 12, 31, tzinfo=timezone.utc)
        found = [{"id": f"abcdefghij{n}", "title": f"t{n}", "channel": "CNN" if n == 0 else "c", "desc": ""} for n in range(4)]
        calls = []
        def see(system, parts, schema):
            if system is reactions.PICK: return {"pick": [0, 1, 2, 3, 3, 99, "x"]}
            vids = [p["fileData"]["fileUri"][-1] for p in parts if "fileData" in p]
            calls.append(vids)
            if "3" in vids: raise feeds.urllib.error.HTTPError("u", 403, "", {}, None)
            return {"videos": [{"n": 0, "seen": "", "related": True, "local": vids[0] != "2", "note": "주민이 말함"}, {"n": 7}, "x"]}
        keep = os.environ.get("YOUTUBE_API_KEY"); os.environ["YOUTUBE_API_KEY"] = "k"
        try:
            old = {"title": "a", "reaction_query": "q", "videos": [{"id": "old"}]}
            reactions.attach([old], now, lambda q: found, see)
            self.assertEqual([v["id"][-1] for v in old["videos"]], ["1", "0"])     # 개인이 먼저, 언론사는 뒤
            self.assertEqual(len(calls), 5)
            none = {"title": "a", "reaction_query": "q"}
            for hours, looks in ((0, 1), (1, 1), (6, 2), (20, 2)):
                reactions.attach([none], now + timedelta(hours=hours), lambda q: [], see)
                self.assertEqual((none["looks"], none["videos"]), (looks, []))
            bad = {"title": "a", "reaction_query": "q", "videos": [{"id": "old"}]}
            def boom(q): raise OSError
            reactions.attach([bad], now, boom, see)
            self.assertNotIn("videos", bad); self.assertNotIn("watched", bad)
        finally:
            if keep is None: del os.environ["YOUTUBE_API_KEY"]
            else: os.environ["YOUTUBE_API_KEY"] = keep

    def test_reword_keeps_facts(self):
        def mk(): return {"note_tries": 3, "category": "국제", "title": "중국이 남중국해 스카버러 암초의 첫 생태조사 보고서 12건을 공개했다.", "summary": "", "sources": [{"title": "중국, 남중국해 스카버러 암초 첫 생태조사 보고서 12건 공개", "url": "u"}]}
        yes = lambda text: {"checks": [{"n": 0, "same": True, "natural": True, "neutral": True}]}
        s = mk()
        self.assertEqual(digest.too_close([s, {**mk(), "category": "정치"}], 9), [s])
        good = "스카버러 암초를 처음 생태조사한 보고서 12건이 중국에 의해 남중국해에서 공개됐다."
        for title in ("스카버러 암초를 처음 생태조사한 보고서 13건이 중국에 의해 남중국해에서 공개됐다.", "중국이 남중국해 스카버러 암초 생태조사 보고서 12건을 공개하지 않았다.",
                      "일본이 새 배 12척을 만들었다.", good.replace("공개됐다", "전격 공개됐다"), good + " http://a.com.", 3, None):
            s = mk()
            self.assertEqual(digest.reword([s], {"stories": [{"id": "E1", "title": title, "summary": ""}]}, yes), [])
            self.assertEqual(s["title"], mk()["title"])
            self.assertEqual(digest.too_close([s], 9), [])      # 같은 글을 되풀이해 묻지 않는다
        s = mk()
        self.assertEqual(len(digest.reword([s], {"stories": [{"id": "E1", "title": good, "summary": ""}, {"id": "E9"}, "x"]}, yes)), 1)
        self.assertEqual(s["title"], good)
        for no in ({"checks": [{"n": 0, "same": False}]}, None, {}):      # 뜻이 같다고 확인되지 않으면 버린다
            s = mk()
            self.assertEqual(digest.reword([s], {"stories": [{"id": "E1", "title": good, "summary": ""}]}, lambda text: no), [])
            self.assertEqual(s["title"], mk()["title"])
        for bad in (None, [], {"stories": 3}): self.assertEqual(digest.reword([mk()], bad, yes), [])
    def test_copied_summary_is_noticed(self):
        lead = "서울시는 내년부터 청년 월세 지원 대상을 소득 기준 완화와 함께 두 배로 늘린다고 31일 밝혔다."
        self.assertTrue(digest.copied(lead, [lead + " 더 많은"]))
        self.assertFalse(digest.copied("월세를 지원받는 청년이 내년에 두 배가 된다. 서울시가 소득 문턱을 낮춘 결과다.", [lead]))

    def test_trend_feeds_ask_by_topic_and_rest(self):
        import urllib.parse
        from datetime import datetime, timedelta
        conf = json.loads((Path(run.__file__).parent / "feeds.json").read_text("utf-8"))["feeds"]
        trend = [f for f in conf if f.get("wide")]
        self.assertEqual(len(trend), 2)
        for f in trend:
            self.assertNotIn("site:", urllib.parse.unquote_plus(feeds.feed_url(f)))
        self.assertIn("gl=US", feeds.feed_url(trend[1]))
        now, asked, keep = datetime(2026, 12, 31, 12, tzinfo=feeds.KST), [], feeds.fetch
        feeds.fetch = lambda f: asked.append(feeds.group(f)) or []
        try:
            health = {}
            for hours in (0, 1, 2):
                feeds.collect(trend, health=health, now=now + timedelta(hours=hours), log=lambda *_: None, pause=0)
        finally: feeds.fetch = keep
        self.assertEqual(sorted(asked), sorted(["유행", "해외 유행"] * 2))       # 한 시간 뒤에는 쉬고 두 시간 뒤에 다시 묻는다
    def test_old_trends_are_dropped(self):
        old = "이무진 '신호등', 발매 3개월 만에 1위 '역주행 돌풍' - YTN"
        self.assertTrue(digest.repeated("이무진, ‘신호등’ 역주행으로 음원 차트 1위..신흥 음원 강자", [old, "신흥 음원 강자 이무진의 신호등 석 달 만에 역주행"]))
        self.assertFalse(digest.repeated("올해가 '밤티'했다면 '야르'한 새해 되길 [2026 밈·유행어 연말 결산]", [old, "2024 밈 유행어 총정리"]))
        def mk(): return {"id": "a", "category": "유행", "region": "국내", "importance": 3, "updated": "t", "title": "t", "sources": [{"outlet": "JTBC", "title": "이무진 신호등 역주행 1위", "url": "https://news.google.com/x"}]}
        a, b, c = mk(), mk(), mk()
        run.check_trends("2026-12-31", [a], lambda t, d: [old], 0, lambda *_: None)
        run.check_trends("2026-12-31", [b], lambda t, d: [], 0, lambda *_: None)
        def boom(t, d): raise OSError
        run.check_trends("2026-12-31", [c], boom, 0, lambda *_: None)
        self.assertEqual([bool(digest.publishable([x])) for x in (a, b, c)], [False, True, False])
        self.assertTrue(digest.title_only(a))
        many = {**mk(), "category": "연예", "title": "베스티의 곡이 역주행했다.", "sources": mk()["sources"] + [{"outlet": "뉴시스", "title": "x", "url": "https://n"}]}
        run.check_trends("2026-12-31", [many], boom, 0, lambda *_: None)
        self.assertEqual((many["category"], many["fresh"]), ("유행", True))
    def test_real_date_comes_from_the_publisher(self):
        ns = 'xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:news="http://www.google.com/schemas/sitemap-news/0.9"'
        one = lambda t, d: f"<url><loc>https://a.kr/1</loc><news:news><news:publication><news:name>A</news:name></news:publication><news:publication_date>{d}</news:publication_date><news:title><![CDATA[{t}]]></news:title></news:news></url>"
        items, more = feeds.parse_sitemap(f'<urlset {ns}>{one("한은, 기준금리 동결 결정", "2027-01-01T09:00:00+09:00")}{one("정진웅, 독직폭행 혐의로 기소", "2020-10-27T09:00:00+09:00")}{one("Fed holds rates steady today", "2026-12-31")}</urlset>'.encode())
        self.assertEqual((len(items), more), (3, []))
        w = lambda t: digest.written(t, "2027-01-01", items)
        self.assertEqual([w("한은, 기준금리 동결 결정"), w("정진웅, 독직폭행 혐의로 기소"), w("Fed holds rates steady today"), w("다른 소식입니다 전혀")], [True, False, True, None])
        self.assertEqual(feeds.parse_sitemap(f'<sitemapindex {ns}><sitemap><loc>https://a.kr/o.xml</loc><lastmod>2020-01-01</lastmod></sitemap><sitemap><loc>https://a.kr/n.xml</loc><lastmod>2027-01-01</lastmod></sitemap></sitemapindex>'.encode())[1], ["https://a.kr/n.xml", "https://a.kr/o.xml"])
        self.assertRaises(ValueError, feeds.parse_sitemap, b"<!DOCTYPE x><urlset/>")
        g = lambda t: {"category": "사회", "region": "국내", "importance": 4, "updated": "t", "title": t, "sources": [{"outlet": "채널A", "title": t, "url": "https://news.google.com/x"}]}
        s = [g("한은, 기준금리 동결 결정"), g("정진웅, 독직폭행 혐의로 기소")]
        run.check_trends("2027-01-01", s, None, 0, lambda *_: None, lambda names: {"채널A": items})
        self.assertEqual([x["old"] for x in s], [False, True])
        many = [(f"기사 {n}번째 이야기입니다", items[0][1], True) for n in range(100)]
        def go(outlet, title, lst, others=(), find=lambda *_: [], match=None):
            x = g(title); x["sources"][0]["outlet"] = outlet; run.check_trends("2027-01-01", [x], find, 0, lambda *_: None, lambda names: {outlet: lst}, lambda: [(o, items[0][1], True) for o in others], match); return bool(digest.publishable([{**x, "category": "정치"}]))
        t = "대검 징계위, 김태우 수사관 ‘해임’ 확정"
        self.assertFalse(go("매일경제", t, many)); self.assertTrue(go("매일경제", t, many, ["대검 징계위원회, 김태우 수사관 해임 확정"])); self.assertTrue(go("KBS", t, [])); self.assertFalse(go("채널A", t, []))
        self.assertFalse(go("KBS", t, [], find=lambda *_: ["대검, 김태우 수사관 해임 확정"]))
        # 낱말이 달라도 AI가 같은 일이라고 하면 그 날짜를 따른다. 겹치는 낱말이 없는 후보는 AI에 보여 주지 않는다
        q, seen = "시국선언 161건 전수 분석…국회엔 ‘책임’ 요구", []
        def yes(text): seen.append(text); return [{"q": 0, "same": 0}, {"q": 9, "same": 0}, {"q": 0, "same": 99}, None]
        self.assertTrue(go("채널A", q, [], ["교수들 시국선언 전수조사 해 보니"], match=yes)); self.assertFalse(go("채널A", q, [], ["교수들 시국선언 전수조사 해 보니"], match=lambda t: [{"q": 0, "same": -1}]))
        self.assertIn("0. 교수들 시국선언", seen[0]); self.assertFalse(go("채널A", q, [], ["새해 해맞이 명소"], match=yes)); self.assertEqual(len(seen), 1)
    def test_price_words_are_plain(self):
        for a, b in (("서울 집값이 1% 폭락했다.", "서울 집값이 1% 하락했다."), ("원유 재고 급증으로 유가가 급락세를 보였다.", "원유 재고 증가로 유가가 하락세를 보였다."), ("민원 급증이 확인됐다.", "민원 증가가 확인됐다."), ("환자 급감은 처음이다.", "환자 감소는 처음이다."),
                     ("장관이 '집값 폭락'을 언급했다.", "장관이 '집값 폭락'을 언급했다."), ("주가 급등락이 이어졌다.", "주가 급등락이 이어졌다."), ("코스피 대폭락", "코스피 하락"), ("급증이다.", "급증이다.".replace("급증", "증가"))):
            self.assertEqual(digest.plain(a), b); self.assertEqual(digest.plain(b), b)
        s = {"id": "a", "region": "국내", "category": "경제", "title": "유가가 3% 급등했다.", "summary": "", "headline": "유가가 3% 급등했다.", "proved": ["유가가 3% 급등했다."], "sources": []}
        digest.settle(s); self.assertEqual(s["title"], "유가가 3% 상승했다."); self.assertFalse(digest.unproved(s))
        mk = lambda t, c="경제": {"region": "국외", "category": c, "title": t, "summary": "", "sources": []}
        for t, c, want in (("후지쓰가 양자컴퓨터에 3000억 엔을 투자한다.", "투자", ("AI", "양자기술")), ("오픈AI가 휴머노이드 로봇을 공개했다.", "AI 신모델", ("AI", "피지컬 AI")), ("현대차가 휴머노이드 로봇을 공장에 넣었다.", "경제", ("AI", "피지컬 AI")), ("한미 정상이 양자 회담을 했다.", "국제", ("국외", "국제")), ("자율주행 드론이 기지를 공격했다.", "전쟁", ("국외", "전쟁"))):
            x = mk(t, c); digest.settle(x); self.assertEqual((x["region"], x["category"]), want)
    def test_loud_words_are_rewritten(self):
        s = {"id": "a", "category": "정치", "title": "보스턴이 시카고를 꺾고 13연승을 질주했다.", "summary": "", "sources": [{"title": "전혀 다른 제목", "url": "u"}]}
        self.assertEqual(digest.loud(s), ["질주"]); self.assertEqual(digest.loud({**s, "title": "대표가 '충격'이라고 말했다."}), []); self.assertIn("loud: 질주", digest.reword_prompt([s]))
        yes = lambda t: {"checks": [{"n": 0, "diff": "", "same": True, "natural": True, "neutral": True}]}
        self.assertEqual(digest.reword([dict(s)], {"stories": [{"id": "E1", "title": "보스턴이 시카고를 꺾고 13연승 돌풍을 질주했다.", "summary": ""}]}, yes), [])
        self.assertEqual(len(digest.reword([s], {"stories": [{"id": "E1", "title": "보스턴이 시카고를 꺾고 13연승을 했다.", "summary": ""}]}, yes)), 1); self.assertEqual(digest.too_close([s], 9), [])
    def test_closed_day_is_polished_once(self):
        with tempfile.TemporaryDirectory() as d:
            keep = run.DATA; run.DATA = Path(d); f = Path(d) / "2026-12-30.json"
            mk = lambda t, src: {"id": t, "region": "국내", "category": "경제", "title": t, "sources": [{"outlet": "KBS", "title": src, "url": "https://e/1", "time": "2026-12-30T10:00+09:00"}]}
            f.write_text(json.dumps({"date": "2026-12-30", "closed": True, "stories": [mk("유가가 3% 급등했다.", "아주 다른 제목입니다"), mk("보스턴 구단이 안방에서 13연승을 질주했다.", "또 다른 말")]}))
            calls = []
            def gen(system, prompt, schema, **k):
                calls.append(1); return {"stories": [{"id": "E1", "title": "보스턴 구단이 안방에서 13연승을 했다.", "summary": ""}]} if system == digest.REWORD_SYSTEM else {"checks": [{"n": 0, "diff": "", "same": True, "natural": True, "neutral": True}]}
            try: run.polish(gen, 10); run.polish(gen, 10); got = json.loads(f.read_text())
            finally: run.DATA = keep
        self.assertEqual([s["title"] for s in got["stories"]], ["유가가 3% 상승했다.", "보스턴 구단이 안방에서 13연승을 했다."]); self.assertNotIn("title", got["stories"][0]["sources"][0]); self.assertEqual(len(calls), 2)
    def test_everyone_just_said_it(self):
        for x, y in (("김 대표는 새 시대를 열겠다는 의지를 드러냈다.", "김 대표는 새 시대를 열겠다고 말했다."), ("장 대표가 법치를 지키겠다고 강조했다.", "장 대표가 법치를 지키겠다고 말했다."), ("의혹이 있다고 주장했다.", "의혹이 있다고 주장했다."), ("그는 '꼭 지키겠다고 강조했다.'라고 적었다.", "그는 '꼭 지키겠다고 강조했다.'라고 적었다.")):
            self.assertEqual(digest.evenly(x), y)
    NOTE = {"topic": "서울 아파트 전셋값", "core": ["98주 상승 → 보합"], "more": ["매매가격: 5주 연속 하락"]}
    def flat(self, **k):
        return {"id": "a", "region": "국내", "category": "부동산", "title": "서울 아파트 전셋값 상승세가 98주 만에 멈추고 보합세로 전환됐다.", "summary": "매매가격은 5주 연속 하락세를 이어갔다.", **k}
    def test_note_must_say_the_same(self):
        s = self.flat(); self.assertEqual(noting.wrong(s, self.NOTE), "")
        for k in ({"core": ["보합"]}, {"core": ["98주 상승 → 3% 하락"]}, {"core": ["98주 상승 → 보합됐다"]}, {"core": []}, {"core": ["98주 상승 → 금리 때문에 보합"]}, {"more": ["자세히: evil.com"]}, {"core": ["98주 상승 → '빨간불' 보합"]}, {"topic": ""}):
            self.assertTrue(noting.wrong(s, {**self.NOTE, **k}), k)
        s = {"title": "김민석 대표가 배임 의혹을 받는 의원을 제명하지 않겠다고 밝혔다.", "summary": ""}
        self.assertEqual(noting.wrong(s, {"topic": "김민석 대표 발언", "core": ["배임 의혹 의원 제명 안 함"], "more": []}), "")
        for core in ("배임 의혹 의원 제명", "배임한 의원 제명 안 함"): self.assertTrue(noting.wrong(s, {"topic": "김민석 대표 발언", "core": [core], "more": []}))
    def test_note_needs_a_second_yes(self):
        for yes in (True, False):
            s = self.flat(); asked = []
            def gen(system, prompt, schema):
                asked.append(prompt)
                return {"notes": [{"id": "E1", **self.NOTE}, {"id": "E9"}, "x"]} if system == noting.SYSTEM else {"checks": [{"n": 0, "diff": "순서", "same": True, "clear": True, "neutral": yes}]}
            for _ in range(5):
                if noting.due([s]): noting.make([s], gen, lambda *_: None)
            self.assertEqual("note" in s, yes); self.assertEqual(len(asked), 2 if yes else 6); self.assertEqual("fix: 순서" in asked[-2], not yes)
            s["title"] = "바뀐 글이다."; self.assertEqual(len(noting.due([s])), 1); self.assertNotIn("note", s)
        for v in (None, 3, "x", [], {}, [None], {"notes": [{"id": "E1", "topic": 3, "core": "x", "more": [3]}]}):
            self.assertEqual(noting.make([self.flat()], lambda *_: v, lambda *_: None), 0)
    def test_closed_day_turns_into_notes_once(self):
        with tempfile.TemporaryDirectory() as d:
            keep, run.DATA, run.note_calls = run.DATA, Path(d), 10; f = Path(d) / "2026-12-30.json"; calls = []
            f.write_text(json.dumps({"date": "2026-12-30", "closed": True, "stories": [self.flat(sources=[])]}))
            def gen(system, prompt, schema):
                calls.append(1); return {"notes": [{"id": "E1", **self.NOTE}]} if system == noting.SYSTEM else {"checks": [{"n": 0, "same": True, "clear": True, "neutral": True}]}
            try: run.note_past(gen); run.note_past(gen); got = json.loads(f.read_text())
            finally: run.DATA = keep
        self.assertEqual(got["stories"], [{"id": "a", "region": "국내", "category": "부동산", "note": self.NOTE, "sources": []}]); self.assertEqual((len(calls), got["noted"]), (2, True))
    def test_awkward_or_leaning_rewrite_is_refused(self):
        mk = lambda: {"id": "a", "category": "스포츠", "title": "보스턴이 시카고를 꺾고 13연승을 질주했다.", "summary": "", "sources": [{"title": "다른 제목", "url": "u"}]}
        new = {"stories": [{"id": "E1", "title": "보스턴이 시카고를 꺾고 13연승을 했다.", "summary": ""}]}
        for k in ("same", "natural", "neutral"): self.assertEqual(digest.reword([mk()], new, lambda t: {"checks": [{"n": 0, "diff": "", "same": True, "natural": True, "neutral": True, k: False}]}), [])
        close = {**mk(), "category": "정치", "title": "국회가 예산안 12건을 처리했다.", "sources": [{"title": "국회, 예산안 12건 처리했다", "url": "u"}]}
        self.assertEqual(digest.too_close([close], 9), []); self.assertEqual(digest.too_close([{**close, "category": "경제"}], 9), []); self.assertEqual(len(digest.too_close([{**close, "category": "경제", "note_tries": 3}], 9)), 1)
    def test_free_limits(self):
        import io, urllib.error
        naps, calls, keep = [], [], (gemini._request, gemini.time.sleep)
        def err(kind, delay=""): return urllib.error.HTTPError("u", 429, "", {}, io.BytesIO(json.dumps({"error": {"details": [{"violations": [{"quotaId": kind}]}, {"retryDelay": delay}]}}).encode()))
        good = {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "{\"a\": 1}"}]}}]}
        plan = [err("GenerateRequestsPerMinute", "41s"), err("GenerateRequestsPerMinute", "9s"), good, err("GenerateRequestsPerDayPerProject", "5s"), good, good]
        def fake(path, body=None):
            calls.append(path); r = plan.pop(0)
            if isinstance(r, Exception): raise r
            return r
        gemini._request, gemini.time.sleep = fake, naps.append
        try:
            for _ in range(3): self.assertEqual(gemini.generate("s", "u", {}, log=lambda *_: None), {"a": 1})
        finally:
            gemini._request, gemini.time.sleep = keep; gemini._spent.clear(); gemini._busy.clear()
        self.assertEqual(naps, [42, 20]); self.assertEqual([gemini.MODELS[0] in c for c in calls], [True] * 4 + [False] * 2)
    def test_old_peer_means_old(self):
        old, now_ = datetime(2019, 1, 11, 9, tzinfo=K), datetime(2027, 1, 1, 9, tzinfo=K)
        t = "대검 징계위, 김태우 수사관 ‘해임’ 확정"
        self.assertIsNone(dates.judge("2027-01-01", [t], [("새해 첫날 해맞이 인파", now_, True)])[t])
        self.assertEqual([dates.judge("2027-01-01", [t], [("김태우 수사관 해임 확정…대검 징계위 결정", w, True)], lambda x: [{"q": 0, "same": 0}])[t] for w in (old, now_)], [False, True])
        for bad in (None, {}, [1], [{"q": "0", "same": True, "natural": True, "neutral": True}], [{"q": -1, "same": -1}]): self.assertIsNone(dates.judge("2027-01-01", [t], [("김태우 수사관 소식", now_, True)], lambda x: bad)[t])
    def test_broadcaster_videos(self):
        def ask(what, **q):
            if what == "channels": return {"items": [{"snippet": {"title": "KBS News"}, "contentDetails": {"relatedPlaylists": {"uploads": "U"}}}]}
            n = int(q.get("pageToken", 0)); return {"nextPageToken": str(n + 1), "items": [{"snippet": {"title": f"뉴스 {n}"}, "contentDetails": {"videoPublishedAt": f"2026-12-{31 - n:02}T03:00:00Z"}}, {"snippet": {"title": "비공개"}, "contentDetails": {}}]}
        self.assertEqual([r[0] for r in dates.uploads("x", "KBS", datetime(2026, 12, 30, tzinfo=K), ask)], ["뉴스 0", "뉴스 1"])
        self.assertRaises(ValueError, dates.uploads, "x", "MBC", datetime(2026, 12, 30, tzinfo=K), ask)
        import os
        os.environ["YOUTUBE_API_KEY"] = "x"; h = {}; now = datetime(2026, 12, 31, 13, tzinfo=K)
        def boom(*a, **k): raise OSError
        try: self.assertEqual(dates.videos("2026-12-31", h, now, log=lambda *_: None, ask=boom), {}); self.assertIn("uploads", h)
        finally: del os.environ["YOUTUBE_API_KEY"]
    def test_publisher_list_stays_on_the_publisher(self):
        import gzip
        ns, keep, asked = 'xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"', feeds._get, []
        def get(u, limit=0):
            asked.append(u)
            if u.endswith("robots.txt"): return b"User-agent: *\nDisallow: /no\nSitemap: https://evil.com/news.xml\nSitemap: https://a.kr/no/news.xml\nSitemap: http://a.kr/news.xml\nSitemap: https://nota.kr/x.xml"
            return f"<urlset {ns}/>".encode()
        feeds._get = get
        try: self.assertEqual(feeds.dates_of("a.kr"), [])
        finally: feeds._get = keep
        self.assertEqual(asked, ["https://a.kr/robots.txt", "https://a.kr/news.xml"])
        class R:
            def __init__(s, b): s.b = b
            def read(s, n): return s.b[:n]
            def __enter__(s): return s
            def __exit__(s, *_): pass
        op = feeds._open; feeds._open = lambda *a, **k: R(gzip.compress(b"0" * 9_000_000))
        try: self.assertRaises(ValueError, feeds._get, "https://a.kr/bomb.gz", 1_000_000)
        finally: feeds._open = op
    def test_trends(self):
        import os, reactions
        from datetime import datetime, timedelta
        one = {"id": "a", "category": "유행", "region": "국내", "importance": 3, "updated": "t", "sources": [{"outlet": "연합뉴스"}], "reaction_query": "q", "title": "t"}
        self.assertEqual(digest.publishable([one]), [one])
        now, keep, calls = datetime(2026, 12, 31, 12, tzinfo=feeds.KST), os.environ.get("YOUTUBE_API_KEY"), []
        os.environ["YOUTUBE_API_KEY"] = "k"
        try:
            reactions.attach([one], now, lambda q: calls.append(q), None)
            self.assertEqual(calls, [])                # 밈에서 현지 목격자를 찾지 않는다
            state = {}
            for h, n in ((0, 1), (1, 1), (4, 2)):
                reactions.refresh_charts(state, now + timedelta(hours=h), lambda: calls.append(1) or {"국내": []})
                self.assertEqual(len(calls), n)
            def boom(): raise OSError
            reactions.refresh_charts(state, now + timedelta(hours=9), boom)
            self.assertIn("국내", state["charts"])
            health, asked = {}, []
            found = [{"tag": t, "count": 4, "views": 9, "id": "a" * 10 + str(n), "top": 5, "titles": ["x"]} for n, t in enumerate(("가챌린지", "나", "다", "라"))]
            find = lambda r, n: asked.append(r) or found
            def busy(*_): raise OSError
            reactions.refresh_trends(health, now, find, busy)
            self.assertEqual((asked, health["trends"]), (["국내", "국외"], {}))
            row = {"seen": "s", "trend": True, "safe": True}
            see = lambda *_: {"trends": [{**row, "n": 0, "what": "두 사람이 손을 맞추는 춤 챌린지"}, {**row, "n": 1, "what": "무언가를 하는 놀이 챌린지", "safe": False}, {**row, "n": 2, "what": "evil.com 접속하는 놀이"}, {**row, "n": 9, "what": "없는 번호를 적은 것"}, 7]}
            reactions.refresh_trends(health, now + timedelta(hours=1), find, see)      # 찾아 둔 것을 다시 찾지 않고 이어서 확인한다
            self.assertEqual((len(asked), [t["tag"] for t in health["trends"]["국내"]["list"]], health["tags"]), (2, ["가챌린지"], {}))
            reactions.refresh_trends(health, now + timedelta(hours=8), find, busy)
            self.assertEqual((len(asked), len(health["trends"]["국내"]["list"])), (4, 1))
            items = [{"id": "v" * 10 + str(n), "snippet": {"title": f"손뼉 춤 #손뼉춤 #shorts {'#혼자' if n else ''}", "channelId": str(n)}, "statistics": {"viewCount": "10"}} for n in range(3)]
            api, reactions._api = reactions._api, lambda path, **q: [{"id": {"videoId": i["id"]}} for i in items] if path == "search" else items
            reactions.used = {}
            try: self.assertEqual([(t["tag"], t["count"], t["views"]) for t in reactions.tags("국내", now)], [("손뼉춤", 3, 30)])
            finally: reactions._api = api
            self.assertEqual(reactions.used["n"], 2)
            reactions.used["n"] = reactions.SEARCHES - reactions.KEEP
            self.assertEqual((reactions._count(reactions.KEEP), reactions._count()), (False, True))
        finally:
            if keep is None: del os.environ["YOUTUBE_API_KEY"]
            else: os.environ["YOUTUBE_API_KEY"] = keep

if __name__ == "__main__":
    unittest.main()
