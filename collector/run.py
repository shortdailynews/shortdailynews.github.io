"""한 번 실행할 때마다 오늘 뉴스를 갱신한다. 자정이 지나면 어제를 마감한다."""
import json, os, sys, time, uuid
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import dates, digest, feeds, gemini, notes, reactions

STORE = Path(os.environ.get("HARU_STORE") or Path(__file__).resolve().parent.parent / "store")
DATA, STATE = STORE / "data", STORE / "state"
BATCH = 60        # 한 번에 많이 주면 AI가 기사 번호를 헷갈린다
MAX_CALLS = 24     # 한 번에 부르는 AI 횟수 상한. 하루 무료 한도를 지키기 위한 값
CHECK_BATCH = 24  # 한 번에 검수할 사건 수
PROVE_BATCH = 14  # 한 번에 근거를 확인할 사건 수
CHECK_WAIT = 6   # 새로 쓰인 사건이 이만큼 쌓이면 검수한다. 마감할 때는 남은 것을 모두 검수한다
REWORD_BATCH, REWORD_WAIT = 15, 4     # 기사와 비슷한 문장을 한 번에 몇 건씩, 몇 건부터 고칠지
TRENDS = 10       # 한 번에 옛 소식인지 확인할 사건 수
LISTED = 100      # 기사 목록이 이만큼 되면 그날 기사가 거의 다 들어 있다고 본다
REPOSTS = {"채널A"}      # 몇 년 전 기사가 오늘 날짜로 자주 나오는데 기사 목록은 읽을 수 없는 곳
TRIES = 12        # 지난날을 채울 때 구글이 막으면 몇 번까지 이어서 물을지
RECHECKS = 3      # 버려진 기사를 다시 묻는 횟수
MAX_SECONDS = 14 * 60   # GitHub이 작업을 끊기 전에 스스로 멈추고 저장한다. 남은 기사는 다음에 읽는다
CLOSE_HOUR = 1    # 밤늦게 난 기사가 늦게 잡히므로 어제는 새벽 1시에 마감한다
NOTE_CALLS = 24   # 정리노트로 줄이는 데 한 번에 쓸 AI 횟수. 기사를 읽고 확인하는 횟수와 따로 센다
STALE_HOURS = 6   # AI 요약이 이만큼 멈추면 GitHub이 실패 메일을 보내게 한다
FORCE_DAYS = 6    # AI가 계속 멈춰 있어도 이만큼 지난 날은 있는 내용으로 마감한다. 그 전에는 AI가 돌아오기를 기다렸다가 마저 정리한다
LONG_GAP = 12     # 이만큼 멈춰 있었으면 어제 기사를 날짜로 다시 찾는다
CATCH_UP = 7      # 멈춰 있던 동안 빠진 날을 며칠 전까지 채울지
AGAIN = ("\n위 새 기사는 처음에 사건으로 묶이지 않았지만 여러 언론사가 다뤘거나 법안, AI, 반도체, 부동산, 금리, 유행에 관한 것이다. 한 곳만 다뤘어도 제도나 산업에 영향을 주는 새 소식이면 사건으로 만든다. 이미 있는 사건이면 그 id(E1 같은 것)에 붙이고, "
         "그날의 주요 뉴스면 새 사건으로 만든다. 그래도 사소하면 버린다. 이미 있는 사건 가운데 같은 사건이 둘 이상으로 나뉘어 있으면 merges로 합친다.")


def read(path, default):
    return json.loads(path.read_text("utf-8")) if path.exists() else default


def write(path, obj, compact=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, **({"separators": (",", ":")} if compact else {"indent": 1})) + "\n", "utf-8")
    tmp.replace(path)


def pack(a):
    return {**{k: a[k] for k in ("id", "outlet", "title", "url")}, "time": a["time"].isoformat(timespec="minutes")}


def unpack(a):
    return {**a, "desc": "", "time": datetime.fromisoformat(a["time"])}


STARTED = time.monotonic()
note_calls = NOTE_CALLS


def check_trends(day, stories, find, pause=2, log=print, lists=None, extra=None, match=None):
    """유행이나 구글에서 찾은 기사 하나뿐인 소식이 옛 기사를 다시 올린 것인지 확인한다. 확인하기 전에는 싣지 않는다.
    1. 언론사가 공개한 기사 목록에서 실제 작성일을 본다. 2. 목록에 없으면 같은 일을 다룬 다른 언론사 기사와 방송사 유튜브의 날짜를 따른다.
    3. 그래도 모르면, 목록이 없는 언론사만 비슷한 옛 기사가 있는지 구글에 묻는다."""
    for s in stories:
        if s["category"] in ("연예", "문화") and digest.TREND.search(s["title"]):
            s["category"] = "유행"
        if s["category"] == "유행" and not s.get("fresh"):      # 여러 언론사가 함께 다뤘으면 오늘 소식이다
            s["fresh"] = len({x["outlet"] for x in s["sources"]}) > 1
    todo = [s for s in stories if not s.get("old") and not s.get("dated") and (digest.title_only(s) or s["category"] == "유행" and not s["fresh"])]
    todo.sort(key=lambda s: s["category"] != "유행")
    known, unsure = lists({s["sources"][0]["outlet"] for s in todo}) if todo and lists else {}, []
    for s in todo:
        x = s["sources"][0]
        real = False if digest.off_season(x["title"], int(day[5:7])) else digest.written(x["title"], day, known.get(x["outlet"], []))
        if real is None:
            unsure.append(s)
            continue
        s["dated"], s["fresh"], s["old"] = True, True, not real
        log(f"{'작성일이 오늘이 아니라 뺌' if s['old'] else '작성일 확인'}: {s['title']}")
    pool = [r for rows in known.values() for r in rows] + (extra() if extra else []) if unsure else []
    said = dates.judge(day, [s["sources"][0]["title"] for s in unsure], pool, match) if pool else {}
    asked, blocked = 0, False
    for s in unsure:
        x = s["sources"][0]
        same = said.get(x["title"])
        if same is not None:
            s["dated"], s["fresh"], s["old"] = True, True, not same
            log(f"{'같은 내용의 기사로 날짜 확인' if same else '같은 내용의 기사가 옛날 것이라 뺌'}: {x['outlet']} {s['title']}")
        elif len(known.get(x["outlet"], [])) >= LISTED or x["outlet"] in REPOSTS:      # 목록에 있어야 할 기사가 없고 같은 소식을 다룬 곳도 없다. 다음 실행에 다시 본다
            s["fresh"] = False
            log(f"작성일을 확인하지 못해 싣지 않음: {x['outlet']} {s['title']}")
        elif not s.get("fresh") and not blocked and asked < TRENDS:
            asked += 1
            try:
                s["old"] = any(digest.repeated(y["title"], find(y["title"], day), 0.5 if s["category"] == "유행" else 0.65) for y in s["sources"][:2])
            except Exception as e:      # 구글이 막으면 다음 실행에 이어서 확인한다
                log(f"옛 소식 확인을 멈춤: {type(e).__name__} {getattr(e, 'code', '')}")
                blocked = True
                continue
            s["fresh"] = True
            log(f"{'옛 소식이라 뺌' if s['old'] else '오늘 소식 확인'}: {x['outlet']} {s['title']}")
            time.sleep(pause)


def note_down(day, stories, generate):
    """확인을 마친 글을 정리노트로 줄인다. 줄이지 못한 사건은 문장 그대로 나간다."""
    global note_calls
    while note_calls > 1 and time.monotonic() - STARTED < MAX_SECONDS and (batch := notes.due(stories)[:notes.BATCH]):
        note_calls -= 2
        try:
            print(f"{day}: {len(batch)}건 가운데 {notes.make(batch, generate)}건을 정리노트로 줄임")
        except gemini.Unavailable as e:
            print(f"::warning::정리노트로 줄이지 못했습니다. 다음 실행 때 다시 합니다. ({e})")
            note_calls = 0


def update_day(day, articles, now, config, generate, budget, health, closing=False, force=False, find=feeds.earlier):
    state = {"seen": [], "stories": [], "loose": [], "again": [], "todo": [], "closed": False, **read(STATE / f"{day}.json", {})}
    if state["closed"]:
        return budget
    seen, again = set(state["seen"]), set(state["again"])
    loose = {a["id"]: unpack(a) for a in state["loose"]}
    todo = [a for a in articles if a["time"].date().isoformat() == day and a["id"] not in seen]
    left = {a["id"]: unpack(a) for a in state["todo"]}      # 지난번에 다 읽지 못한 기사
    print(f"{day}: 새 기사 {len(todo)}건, 밀린 기사 {len(left)}건")
    todo = digest.arrange(list({**left, **{a["id"]: a for a in todo}}.values()))
    ok = True
    descs = {a["url"]: a["desc"] for a in articles if a["desc"]}      # 검수할 때 근거로 보여 준다. 저장하지는 않는다

    def ask(batch, note=""):
        nonlocal budget, ok
        budget -= 1
        view = digest.publishable(state["stories"], held=True) if note else []
        view += [s for s in digest.relevant(state["stories"], batch) if s not in view]
        try:
            answer = generate(digest.SYSTEM, digest.build_prompt(day, view, batch, note), digest.SCHEMA)
        except gemini.Unavailable as e:
            print(f"::warning::요약을 못 했습니다. 다음 실행 때 다시 합니다. ({e})")
            ok = False
            return
        health["ai"] = now.isoformat(timespec="minutes")
        state["stories"], used = digest.apply(state["stories"], batch, answer, lambda: uuid.uuid4().hex[:8], view)
        for a in batch:
            seen.add(a["id"])
            loose.pop(a["id"], None) if a["id"] in used else loose.setdefault(a["id"], a)

    while todo and ok and budget > 0 and time.monotonic() - STARTED < MAX_SECONDS:
        ask(todo[:BATCH])
        if ok:
            todo = todo[BATCH:]

    def check(least):
        """글과 기사가 맞는지 다시 읽힌다. 한 사건에 다른 일이 섞이거나 옛 소식이 글을 덮어쓰는 것을 잡는다."""
        nonlocal budget
        while budget > 0 and time.monotonic() - STARTED < MAX_SECONDS:
            shown = digest.publishable(state["stories"], held=True)
            if sum(map(digest.grown, shown)) < (1 if any(s.get("held") for s in shown) else least):
                return
            batch = digest.check_batch(shown, CHECK_BATCH, all_=closing)
            if not batch:
                return
            budget -= 1
            try:
                answer = generate(digest.CHECK_SYSTEM, digest.check_prompt(day, batch, state["stories"], descs), digest.CHECK_SCHEMA, careful=closing)     # 더 똑똑한 모델은 무료 횟수가 적어 마감할 때만 쓴다
            except gemini.Unavailable as e:
                print(f"::warning::검수를 못 했습니다. 다음 실행 때 다시 합니다. ({e})")
                return
            before = {s["id"]: (s["title"], s["summary"]) for s in batch}
            out, gone = digest.fix(batch, answer, state["stories"], descs)
            state["stories"] = [s for s in state["stories"] if s["id"] not in gone]
            for x in out:
                a = unpack({**x, "id": feeds.article_id(x["outlet"], x["title"])})
                loose[a["id"]] = a
                again.discard(a["id"])
            for s in batch:
                s.pop("unchecked", None)
                s.pop("draft", None)
                s["checked"] = len(s["sources"])
                if closing:
                    s["final"] = len(s["sources"])
                title, summary = before[s["id"]]
                if s["title"] != title:
                    print(f"  고침: {title} => {s['title']}")
                elif s["summary"] != summary:
                    print(f"  설명에서 뺌: {summary} => {s['summary']}")
                if s.get("held"):
                    print(f"  아직 싣지 않음: {s['title']}")
            print(f"{day}: {len(batch)}건 검수, 기사 {len(out)}건 떼어 냄, 사건 {len(gone)}건 합침")

    def prove():
        """새로 쓴 문장마다 기사에 근거가 있는지 확인받는다. 근거가 없는 문장은 빼거나 고치고, 제목을 믿을 수 없는 새 사건은 싣지 않는다."""
        nonlocal budget
        for s in state["stories"]:
            if not s.get("held") and "proved" not in s:       # 이 방법을 쓰기 전에 실은 사건
                s["proved"], s["headline"] = digest.sentences(s), s["title"]
            direct = [x for x in s["sources"] if not x["url"].startswith("https://news.google.com/")]
            if s.pop("reprove", None) and sum(x["url"] in descs for x in direct) * 2 >= max(len(direct), 1):      # 다시 확인하라고 표시한 사건. 기사 앞부분이 아직 남아 있을 때만 한다
                s["proved"] = []
        while budget > 0 and time.monotonic() - STARTED < MAX_SECONDS:
            batch = [s for s in digest.publishable(state["stories"], held=True) if digest.unproved(s) and (s.get("sorted") or not s.get("held"))][:PROVE_BATCH]
            if not batch:
                return
            budget -= 1
            try:
                answer = generate(digest.PROVE_SYSTEM, digest.prove_prompt(batch, descs), digest.PROVE_SCHEMA, think=True)
            except gemini.Unavailable as e:
                print(f"::warning::근거를 확인하지 못했습니다. 다음 실행 때 다시 합니다. ({e})")
                return
            log = digest.prove(batch, answer, descs)
            print(f"{day}: {len(batch)}건의 근거 확인, 문장 {len(log)}개를 고치거나 뺌, 아직 싣지 않은 사건 {sum(bool(s.get('held')) for s in batch)}건")
            for x in log:
                print(f"  근거 없음: {x}")

    if ok and not todo:
        check(0 if closing else CHECK_WAIT)
    for turn in range(RECHECKS if ok and not todo else 0):
        missed = [a for a in digest.overlooked(list(loose.values())) if a["id"] not in again][:BATCH]
        if ok and budget > 0 and time.monotonic() - STARTED < MAX_SECONDS and (missed or (not turn and closing and state["stories"])):     # 마감할 때는 나뉜 사건을 합치려고 꼭 한 번 더 묻는다
            print(f"{day}: 빠졌을 수 있는 기사 {len(missed)}건을 다시 확인")
            ask(missed, AGAIN)
            if ok:
                again.update(a["id"] for a in missed)
    if ok and not todo:
        check(0 if closing else CHECK_WAIT)
    for s in state["stories"]:
        digest.settle(s)
    while ok and budget > 1 and time.monotonic() - STARTED < MAX_SECONDS:      # 기사와 너무 비슷한 문장을 새로 쓴다
        batch = digest.too_close(digest.publishable(state["stories"]), REWORD_BATCH)
        if not batch or (len(batch) < REWORD_WAIT and not closing):
            break
        budget -= 2
        try:
            changed = digest.reword(batch, generate(digest.REWORD_SYSTEM, digest.reword_prompt(batch), digest.REWORD_SCHEMA),
                                    lambda text: generate(digest.SAME_SYSTEM, text, digest.SAME_SCHEMA))
        except gemini.Unavailable as e:
            print(f"::warning::문장을 다시 쓰지 못했습니다. ({e})")
            break
        print(f"{day}: 기사와 비슷하거나 표현이 센 {len(batch)}건 가운데 {len(changed)}건을 새로 씀")
        for a, b in changed:
            print(f"  새로 씀: {a} => {b}")
    for s in state["stories"]:
        digest.settle(s)
        if digest.title_only(s):
            s["summary"] = ""
    prove()
    if any(s.get("recheck") for s in state["stories"]):       # 제목의 근거를 찾지 못한 사건은 새로 쓰게 한 뒤 다시 확인한다
        check(0)
        prove()
    hosts = {}
    for f in config.get("feeds", []):
        for d, o in f.get("google", {}).items():
            if f.get("lang") != "en":
                hosts.setdefault(o, []).append(d)

    def same_day(text):
        """낱말로는 알 수 없는 것을 AI에 묻는다. 같은 내용이면 날짜도 같다고 본다."""
        nonlocal budget
        if budget <= 0:
            return []
        budget -= 1
        try:
            return digest._list(generate(dates.SAME_SYSTEM, text, dates.SAME_SCHEMA), "answers")
        except gemini.Unavailable as e:
            print(f"::warning::같은 내용의 기사를 찾지 못했습니다. ({e})")
            return []

    noon = datetime.fromisoformat(day + "T12:00:00+09:00")
    direct = [x for x in [y for s in state["stories"] for y in s["sources"]] + list(loose.values()) if not x["url"].startswith("https://news.google.com/")]
    check_trends(day, state["stories"], find, lists=lambda names: dates.articles(hosts),
                 extra=lambda: [(x["title"], noon, True) for x in direct] + [r for rows in dates.videos(day, health, now, closing).values() for r in rows], match=same_day)
    checked = not closing or not digest.check_batch(digest.publishable(state["stories"], held=True), 1, all_=True) and not any(digest.unproved(s) for s in digest.publishable(state["stories"], held=True))
    for s in state["stories"]:
        digest.settle(s)
    if closing and force and not (ok and checked):       # AI가 하루 종일 멈췄을 때만 검수하지 못한 사건을 그대로 싣는다
        for s in state["stories"]:
            if not s.get("tries"):
                s.pop("held", None)
    done = ok and not todo and checked
    shown = digest.publishable(state["stories"])
    book = digest.roles(health.get("roles"))
    for s in shown:
        s["title"], s["summary"] = digest.fix_roles(s["title"], book), digest.fix_roles(s["summary"], book)
    for s in shown:
        s.setdefault("added", now.isoformat(timespec="minutes"))
    note_down(day, shown, generate)
    if day == now.date().isoformat():       # 지난날에 오늘 유행을 붙이지 않는다
        reactions.refresh_trends(health, now)
        state["trends"] = {r: t for r, t in health.get("trends", {}).items() if t["list"] and now - datetime.fromisoformat(t["at"]) < timedelta(days=2)}
    if not todo:       # 영상을 보는 일은 AI를 많이 써서, 읽지 못한 기사가 밀려 있으면 미룬다
        reactions.attach(shown)
    if day == now.date().isoformat():       # 지난날에 오늘 순위를 붙이지 않는다
        reactions.refresh_charts(state, now)
    closed = closing and (done or (force and not (ok and checked)))    # 다 못 읽은 것뿐이면 다음 실행에 이어서 읽고 마감한다
    if closed:
        ids = {s["id"] for s in shown}
        print(f"{day}: {len(shown)}건을 싣고 마감. 한 곳만 보도했거나 작아서 싣지 않은 사건:")
        for s in state["stories"]:
            if s["id"] not in ids:
                print(f"  중요도 {s['importance']}, 언론사 {len({x['outlet'] for x in s['sources']})}곳: {s['title']}")
    if state.get("rebuild") and not closed:
        if not done:        # 다시 정리하는 동안에는 전에 올린 뉴스를 그대로 보여 준다
            print(f"{day}: 다시 정리하는 중, {len(todo)}건 남음")
            state.update(seen=sorted(seen), again=sorted(again), loose=[pack(a) for a in loose.values()], todo=[pack(a) for a in todo])
            write(STATE / f"{day}.json", state)
            return budget
        del state["rebuild"]
    write(DATA / f"{day}.json", {
        "date": day, "closed": closed, "updated": now.isoformat(timespec="minutes"), "broadcasters": config["broadcasters"],
        **{k: state[k] for k in ("charts", "trends") if state.get(k)},
        # 언론사가 지은 기사 제목은 사이트에 싣지 않는다. 언론사 이름과 시각, 주소만 준다
        # 정리노트가 있으면 노트만 준다
        "stories": [{**{k: s[k] for k in ("id", "region", "category", "bill_stage", *(("note",) if s.get("note") else ("title", "summary")), "reaction_query", "videos", "added") if s.get(k)},
                     "sources": [{k: x[k] for k in ("outlet", "url", "time")} for x in s["sources"]]} for s in shown]}, compact=True)
    if closed:     # 마감한 날의 작업 기록은 비운다. 기사 목록을 오래 쌓아 두지 않는다
        state = {"seen": [], "stories": [], "loose": [], "again": [], "todo": [], "closed": True}
    else:
        state.update(seen=sorted(seen), again=sorted(again), loose=[pack(a) for a in loose.values()], todo=[pack(a) for a in todo])
    write(STATE / f"{day}.json", state)
    return budget


def polish(generate, budget):
    """기사 제목을 함께 싣던 때에 마감한 날을 지금 기준으로 다듬는다. 기사와 비슷하거나 센 문장을 새로 쓰고, 다 되면 기사 제목을 지운다."""
    for path in sorted(DATA.glob("????-??-??.json"), reverse=True):
        day = read(path, {})
        if not day.get("closed") or not any("title" in x for s in day["stories"] for x in s["sources"]):
            continue
        for s in day["stories"]:
            s.setdefault("summary", "")
            digest.settle(s)
        while budget > 1 and time.monotonic() - STARTED < MAX_SECONDS:
            batch = digest.too_close(day["stories"], REWORD_BATCH)
            if not batch:
                break
            budget -= 2
            try:
                changed = digest.reword(batch, generate(digest.REWORD_SYSTEM, digest.reword_prompt(batch), digest.REWORD_SCHEMA), lambda text: generate(digest.SAME_SYSTEM, text, digest.SAME_SCHEMA))
            except gemini.Unavailable as e:
                print(f"::warning::지난 뉴스를 다듬지 못했습니다. ({e})")
                budget = 0
                break
            print(f"{path.stem}: 마감한 뉴스 {len(batch)}건 가운데 {len(changed)}건을 새로 씀")
            for a, b in changed:
                print(f"  새로 씀: {a} => {b}")
        if not digest.too_close(day["stories"], 1):
            for s in day["stories"]:
                s.pop("worded", None)
                s["sources"] = [{k: x[k] for k in ("outlet", "url", "time")} for x in s["sources"]]
        write(path, day, compact=True)
        return


def note_past(generate):
    """마감한 날 가운데 아직 문장으로 된 뉴스를 정리노트로 줄인다. 새 날부터 한다."""
    for path in sorted(DATA.glob("????-??-??.json"), reverse=True):
        if note_calls < 2:
            return
        day = read(path, {})
        if not day.get("closed") or day.get("noted"):
            continue
        rest = [s for s in day["stories"] if not s.get("note")]
        for s in rest:
            s["note_of"] = notes.source(s)
        note_down(path.stem, rest, generate)
        left = len(notes.due(rest))
        for s in day["stories"]:
            for k in ("note_of", *(("title", "summary") if s.get("note") else ()), *(("note_tries", "note_why") if s.get("note") or not left else ())):
                s.pop(k, None)
        if not left:
            day["noted"] = True
        write(path, day, compact=True)


def unfinished(today):
    """마감하지 못했거나 아예 비어 있는 지난날. 사이트를 시작하기 전 날은 빼고, 오래된 날부터 준다."""
    first = min((p.stem for p in DATA.glob("????-??-??.json")), default=None)
    if not first:
        return []
    days = [(today - timedelta(days=n)).isoformat() for n in range(CATCH_UP, 0, -1)]
    return [d for d in days if d >= first and not read(STATE / f"{d}.json", {}).get("closed")]


def backfill(day, now, config, collect):
    """지난날의 기사를 모은다. 구글이 막으면 어디까지 물었는지 적어 두고 다음 실행에 이어서 묻는다."""
    path = STATE / f"{day}.json"
    state = read(path, {})
    asked, left = state.setdefault("asked", {}), []
    found = collect(config["feeds"], day=day, now=now, asked=asked, left=left)
    state["tries"] = state.get("tries", 0) + 1
    write(path, state)
    return found, not left or state["tries"] >= TRIES


def main(now=None, collect=feeds.collect, generate=gemini.generate):
    global note_calls
    note_calls = NOTE_CALLS
    now = now or datetime.now(feeds.KST)
    today, yesterday = now.date().isoformat(), (now.date() - timedelta(days=1)).isoformat()
    config = read(Path(__file__).parent / "feeds.json", None)
    health = read(STATE / "health.json", {})
    reactions.used = health.setdefault("searches", {})
    pending = unfinished(now.date())
    ran = health.get("ran")
    if ran and yesterday in pending and now - datetime.fromisoformat(ran) > timedelta(hours=LONG_GAP):       # 오래 쉬었으면 최근 기사만 봐서는 어제 새벽 기사가 빠진다
        write(STATE / f"{yesterday}.json", {**read(STATE / f"{yesterday}.json", {}), "refill": True})
    articles = collect(config["feeds"], health=health, now=now)
    if not articles:
        print("::error::기사를 하나도 못 읽었습니다.")
        return 1
    health["ran"] = now.isoformat(timespec="minutes")
    health["roles"] = digest.count_roles(health.get("roles"), (f"{a['title']} . {a['desc']}" for a in articles))
    # 지금 들어온 뉴스가 먼저다. 어제를 마감할 몫은 남겨 둔다
    kept = MAX_CALLS // 2 if yesterday in pending else 0
    budget = kept + update_day(today, articles, now, config, generate, MAX_CALLS - kept, health)
    for day in pending:
        if day == yesterday:
            more, full = [], True
            if read(STATE / f"{day}.json", {}).get("refill"):       # 통째로 다시 채우라고 표시한 날
                more, full = backfill(day, now, config, collect)
            budget = update_day(day, articles + more, now, config, generate, budget, health, closing=full and now.hour >= CLOSE_HOUR)
    old = [d for d in pending if d != yesterday][:1]
    if old and budget >= 4:       # 멈춰 있던 날은 한 번에 하루씩, 남는 힘으로 채운다
        print(f"{old[0]}: 빠진 날 채우기")
        back, full = backfill(old[0], now, config, collect)
        update_day(old[0], back, now, config, generate, budget, health, closing=full and bool(back or read(STATE / f"{old[0]}.json", {}).get("stories")), force=(now.date() - datetime.fromisoformat(old[0]).date()).days >= FORCE_DAYS)
    else:
        polish(generate, budget)
    note_past(generate)
    for p in STATE.glob("????-??-??.json"):       # 오래된 '마감함' 표시는 지운다
        if p.stem < (now.date() - timedelta(days=CATCH_UP + 1)).isoformat():
            p.unlink()
    health.setdefault("ai", now.isoformat(timespec="minutes"))
    write(STATE / "health.json", health)
    write(DATA / "index.json", {"days": sorted(p.stem for p in DATA.glob("????-??-??.json"))}, compact=True)
    return 0


def stale(now=None):
    now = now or datetime.now(feeds.KST)
    last = read(STATE / "health.json", {}).get("ai")
    late = not last or now - datetime.fromisoformat(last) > timedelta(hours=STALE_HOURS)
    return bool(late and now.hour in (9, 21) and now.minute < 30)     # 메일은 하루 두 번까지만


if __name__ == "__main__":
    if sys.argv[1:] == ["--stale"]:
        print("true" if stale() else "false")
        sys.exit()
    if not os.environ.get("GEMINI_API_KEY"):
        sys.exit("GEMINI_API_KEY가 없습니다.")
    sys.exit(main())
