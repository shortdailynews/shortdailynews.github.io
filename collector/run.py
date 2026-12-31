"""한 번 실행할 때마다 오늘 뉴스를 갱신한다. 자정이 지나면 어제를 마감한다."""
import json, os, sys, time, uuid
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import digest, feeds, gemini, reactions

STORE = Path(os.environ.get("HARU_STORE") or Path(__file__).resolve().parent.parent / "store")
DATA, STATE = STORE / "data", STORE / "state"
BATCH = 60        # 한 번에 많이 주면 AI가 기사 번호를 헷갈린다
MAX_CALLS = 14     # 한 번에 부르는 AI 횟수 상한. 하루 무료 한도를 지키기 위한 값
RECHECKS = 3      # 버려진 기사를 다시 묻는 횟수
MAX_SECONDS = 14 * 60   # GitHub이 작업을 끊기 전에 스스로 멈추고 저장한다. 남은 기사는 다음에 읽는다
CLOSE_HOUR = 1    # 밤늦게 난 기사가 늦게 잡히므로 어제는 새벽 1시에 마감한다
STALE_HOURS = 6   # AI 요약이 이만큼 멈추면 GitHub이 실패 메일을 보내게 한다
FORCE_HOUR = 9    # AI가 계속 실패해도 이때는 있는 내용으로 마감한다
CATCH_UP = 7      # 멈춰 있던 동안 빠진 날을 며칠 전까지 채울지
AGAIN = ("\n위 새 기사는 처음에 사건으로 묶이지 않았지만 여러 언론사가 다뤘거나 법안, AI, 반도체, 부동산, 금리에 관한 것이다. 한 곳만 다뤘어도 제도나 산업에 영향을 주는 새 소식이면 사건으로 만든다. 이미 있는 사건이면 그 id(E1 같은 것)에 붙이고, "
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


def update_day(day, articles, now, config, generate, budget, health, closing=False, force=False):
    state = {"seen": [], "stories": [], "loose": [], "again": [], "todo": [], "closed": False, **read(STATE / f"{day}.json", {})}
    if state["closed"]:
        return budget
    state.pop("refill", None)
    seen, again = set(state["seen"]), set(state["again"])
    loose = {a["id"]: unpack(a) for a in state["loose"]}
    todo = [a for a in articles if a["time"].date().isoformat() == day and a["id"] not in seen]
    left = {a["id"]: unpack(a) for a in state["todo"]}      # 지난번에 다 읽지 못한 기사
    print(f"{day}: 새 기사 {len(todo)}건, 밀린 기사 {len(left)}건")
    todo = digest.arrange(list({**left, **{a["id"]: a for a in todo}}.values()))
    ok = True

    def ask(batch, note=""):
        nonlocal budget, ok
        budget -= 1
        view = digest.publishable(state["stories"]) if note else []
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
    for turn in range(RECHECKS if ok and not todo else 0):
        missed = [a for a in digest.overlooked(list(loose.values())) if a["id"] not in again][:BATCH]
        if ok and budget > 0 and time.monotonic() - STARTED < MAX_SECONDS and (missed or (not turn and closing and state["stories"])):     # 마감할 때는 나뉜 사건을 합치려고 꼭 한 번 더 묻는다
            print(f"{day}: 빠졌을 수 있는 기사 {len(missed)}건을 다시 확인")
            ask(missed, AGAIN)
            if ok:
                again.update(a["id"] for a in missed)
    done = ok and not todo
    shown = digest.publishable(state["stories"])
    reactions.attach(shown)
    closed = closing and (done or (force and not ok))    # 다 못 읽은 것뿐이면 다음 실행에 이어서 읽고 마감한다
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
        "stories": [{k: s[k] for k in ("id", "region", "category", "bill_stage", "title", "summary", "sources", "reaction_query", "videos") if s.get(k)}
                    for s in shown]}, compact=True)
    if closed:     # 마감한 날의 작업 기록은 비운다. 기사 목록을 오래 쌓아 두지 않는다
        state = {"seen": [], "stories": [], "loose": [], "again": [], "todo": [], "closed": True}
    else:
        state.update(seen=sorted(seen), again=sorted(again), loose=[pack(a) for a in loose.values()], todo=[pack(a) for a in todo])
    write(STATE / f"{day}.json", state)
    return budget


def unfinished(today):
    """마감하지 못했거나 아예 비어 있는 지난날. 사이트를 시작하기 전 날은 빼고, 오래된 날부터 준다."""
    first = min((p.stem for p in DATA.glob("????-??-??.json")), default=None)
    if not first:
        return []
    days = [(today - timedelta(days=n)).isoformat() for n in range(CATCH_UP, 0, -1)]
    return [d for d in days if d >= first and not read(STATE / f"{d}.json", {"closed": False})["closed"]]


def main(now=None, collect=feeds.collect, generate=gemini.generate):
    now = now or datetime.now(feeds.KST)
    today, yesterday = now.date().isoformat(), (now.date() - timedelta(days=1)).isoformat()
    config = read(Path(__file__).parent / "feeds.json", None)
    health = read(STATE / "health.json", {})
    pending = unfinished(now.date())
    articles = collect(config["feeds"], health=health, now=now)
    if not articles:
        print("::error::기사를 하나도 못 읽었습니다.")
        return 1
    budget = MAX_CALLS
    for day in pending:
        if day == yesterday:
            again = read(STATE / f"{day}.json", {}).get("refill")       # 통째로 다시 채우라고 표시한 날
            budget = update_day(day, articles + (collect(config["feeds"], day=day, now=now) if again else []), now, config, generate, budget, health, closing=now.hour >= CLOSE_HOUR, force=now.hour >= FORCE_HOUR)
    budget = update_day(today, articles, now, config, generate, budget, health)
    old = [d for d in pending if d != yesterday][:1]
    if old and budget >= 4:       # 멈춰 있던 날은 한 번에 하루씩, 남는 힘으로 채운다
        print(f"{old[0]}: 빠진 날 채우기")
        back = collect(config["feeds"], day=old[0], now=now)
        update_day(old[0], back, now, config, generate, budget, health, closing=bool(back))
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
