"""Gemini 무료 등급 호출. 키는 환경변수로만 받고 로그에 남기지 않는다."""
import json, os, re, time, urllib.error, urllib.request

from feeds import open_with_key

BASE = "https://generativelanguage.googleapis.com/v1beta/"
MODELS = ["gemini-3.5-flash-lite", "gemini-3.6-flash", "gemini-3.8-flash"]


CAREFUL = ["gemini-3.8-flash", "gemini-3.6-flash"]      # 검수처럼 꼼꼼해야 하는 일에 먼저 쓴다. 무료 횟수가 적어 다 쓰면 위 모델로 넘어간다
_spent, _busy = set(), set()        # 이번 실행에서 하루 무료 횟수가 끝난 모델, 붐벼서 꼼꼼한 일에 쓰지 않을 모델


class Unavailable(Exception):
    pass


def _request(path, body=None):
    req = urllib.request.Request(BASE + path, method="POST" if body else "GET",
                                 data=json.dumps(body).encode() if body else None,
                                 headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"], "Content-Type": "application/json"})
    with open_with_key(req, timeout=120) as r:
        return json.load(r)


def limit_of(e):
    """429의 까닭. (하루 한도가 끝났는가, 몇 초 기다리라고 했는가, 어떤 한도인가)"""
    try:
        text = e.read(20000).decode("utf-8", "replace")
    except Exception:
        return False, 0, ""
    kinds = sorted(set(re.findall(r'"quotaId":\s*"([\w-]{1,80})"', text)))
    wait = re.search(r'"retryDelay":\s*"(\d+)', text)
    return any("PerDay" in k for k in kinds), int(wait[1]) if wait else 0, " ".join(kinds)


def newest_flash_models():
    """미리 적어 둔 모델이 모두 종료됐을 때, 지금 쓸 수 있는 Flash 계열을 새 것부터 고른다."""
    names = [m["name"].split("/", 1)[1] for m in _request("models?pageSize=200").get("models", [])
             if "generateContent" in m.get("supportedGenerationMethods", [])]
    ok = [n for n in names if re.fullmatch(r"gemini-[\d.]+-flash(-lite)?", n)]
    version = lambda n: [int(x) for x in re.findall(r"\d+", n)]
    return sorted(ok, key=lambda n: ("lite" in n, version(n)), reverse=True)


def generate(system, user, schema, log=print, careful=False, think=False):
    body = {"systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {"temperature": 0.1, "maxOutputTokens": 32768,
                                 "responseMimeType": "application/json", "responseSchema": schema}}
    if think:      # 사실을 확인할 때는 더 오래 생각하게 한다
        body["generationConfig"]["thinkingConfig"] = {"thinkingLevel": "high"}
    queue, tried, listed = [m for m in dict.fromkeys(([m for m in CAREFUL if m not in _busy] if careful else []) + MODELS) if m not in _spent], set(), False
    began = time.monotonic()
    while queue or not listed:
        if not queue:
            listed = True
            try:
                queue = [m for m in newest_flash_models() if m not in tried and m not in _spent][:3]
            except (urllib.error.URLError, OSError, ValueError) as e:
                raise Unavailable(f"모델 목록을 못 읽음: {type(e).__name__}")
            continue
        model = queue.pop(0)
        tried.add(model)
        for attempt in range(3):
            pause = 20
            if time.monotonic() - began > 300:
                raise Unavailable("구글 서버가 느려서 이번에는 그만둠")
            try:
                res = _request(f"models/{model}:generateContent", body)
                cand = res["candidates"][0]
                if cand.get("finishReason") not in (None, "STOP"):
                    raise ValueError(f"finishReason {cand.get('finishReason')}")
                return json.loads("".join(p.get("text", "") for p in cand["content"]["parts"] if not p.get("thought")))
            except urllib.error.HTTPError as e:
                over, wait, kind = limit_of(e) if e.code == 429 else (False, 0, "")
                log(f"{model}: HTTP {e.code} {kind} {f'{wait}초 뒤' if wait else ''}".rstrip())
                if over:      # 하루 무료 횟수가 끝났다. 이번 실행에서는 다시 부르지 않는다
                    _spent.add(model)
                    break
                pause = min(max(wait + 1, 20), 65)      # 1분 한도에 걸린 것이면 알려 준 만큼 기다린다
                if e.code in (401, 403):
                    raise Unavailable("API 키가 거절됨. GEMINI_API_KEY를 확인하세요.")
                if e.code == 404:
                    break
                if e.code == 400 and body["generationConfig"].pop("thinkingConfig", None):
                    continue
            except (urllib.error.URLError, OSError, ValueError, KeyError, IndexError) as e:
                log(f"{model}: {type(e).__name__} {str(e)[:100]}")
            if careful and model in CAREFUL:      # 붐비거나 무료 횟수가 끝났다. 기다리지 않고 이번 실행에서는 다른 모델을 쓴다
                _busy.add(model)
                break
            if attempt < (2 if model == MODELS[0] else 1):
                time.sleep(pause)
            else:
                break
    raise Unavailable("쓸 수 있는 모델이 없음")


def see(system, parts, schema, model=MODELS[0]):
    """영상이나 짧은 글을 묻는다. 붐비면 두 번까지 다시 묻는다. 덤으로 하는 일이라 다른 모델의 무료 횟수를 쓰지 않는다."""
    body = {
        "systemInstruction": {"parts": [{"text": system}]}, "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {"temperature": 0, "maxOutputTokens": 8192, "mediaResolution": "MEDIA_RESOLUTION_LOW",
                             "responseMimeType": "application/json", "responseSchema": schema}}
    for wait in (10, 20, None):
        try:
            res = _request(f"models/{model}:generateContent", body)
            break
        except urllib.error.HTTPError as e:
            if e.code not in (500, 503) or wait is None:
                raise
            time.sleep(wait)
    return json.loads("".join(p.get("text", "") for p in res["candidates"][0]["content"]["parts"] if not p.get("thought")))
