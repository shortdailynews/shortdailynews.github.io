// 화면에 넣는 글자는 모두 textContent로만 넣는다. innerHTML은 쓰지 않는다.
const $ = (id) => document.getElementById(id);
const DAY = /^\d{4}-\d{2}-\d{2}$/;
const today = () => new Date(Date.now() + 9 * 3600e3).toISOString().slice(0, 10);   // 한국 날짜

let days = [];
let current = today();
let lastToday = current;
let shown = "";
let region = null;                      // 크게 펼친 칸. 넓은 화면에서 비어 있으면 세 칸을 나란히 편다
const REGIONS = ["국내", "국외", "AI"];
const wide = matchMedia("(min-width: 60rem)");
const CATS = ["유행", "정치", "법안", "정책", "경제", "부동산", "투자", "사회", "재난", "의료", "전쟁", "군사", "외교", "국제", "과학·IT", "문화", "연예", "스포츠",
  "AI 기업", "AI 신모델", "AI 정책", "AI 투자", "AI 발언", "피지컬 AI", "양자기술", "반도체", "기술유출"];
let cat = null;                         // 고른 카테고리. 그 뉴스를 칸마다 맨 위로 올린다
let last = null;                        // 지금 화면에 그린 하루치 뉴스
const places = {};                      // 칸마다 읽던 자리
let turn = 0;

function el(tag, props = {}, ...kids) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...kids);
  return node;
}

function link(url, text) {
  let ok = false;
  try { ok = ["https:", "http:"].includes(new URL(url).protocol); } catch { /* 주소가 아니면 글자로만 보여 준다 */ }
  return ok ? el("a", { href: url, target: "_blank", rel: "noopener noreferrer", textContent: text }) : document.createTextNode(text);
}

function korean(day) {
  const d = new Date(day + "T00:00:00Z");
  return new Intl.DateTimeFormat("ko-KR", { dateStyle: "full", timeZone: "UTC" }).format(d);
}

const clock = (iso) => {
  const d = new Date(iso ?? NaN);
  return isNaN(d) ? "" : new Intl.DateTimeFormat("ko-KR", { hour: "numeric", minute: "2-digit", timeZone: "Asia/Seoul" }).format(d);
};

// 보고 있는 날과 다른 날이면 날짜도 적는다
const when = (iso) => {
  const t = clock(iso);
  if (!t || String(iso).slice(0, 10) === current) return t;
  const [, m, d] = String(iso).split(/[-T]/);
  return `${+m}월 ${+d}일 ${t}`;
};

// 한 건이 깨져 있어도 그 한 건만 빼고 나머지 하루는 그대로 보여 준다
function attempt(make) {
  try { return [make()]; } catch { return []; }
}

function omr(all, sources) {
  const on = new Set(sources.map((s) => s.outlet));
  const list = el("ul", { className: "omr" });
  list.setAttribute("aria-label", "보도한 방송사");
  for (const name of all) {
    const hit = on.has(name);
    const li = el("li", { className: hit ? "on" : "", textContent: name });
    li.append(el("span", { className: "sr", textContent: hit ? " 보도함" : " 찾지 못함" }));
    list.append(li);
  }
  return list;
}

function reactions(s) {
  if (!s.reaction_query) return null;
  const q = encodeURIComponent(s.reaction_query);
  const list = el("ul");
  const trend = s.category === "유행";
  for (const v of s.videos ?? []) {
    if (v.note && /^[\w-]{11}$/.test(v.id)) list.append(el("li", {}, link("https://www.youtube.com/watch?v=" + v.id, v.note), ` ${v.channel}`));
  }
  list.append(
    el("li", {}, link("https://www.tiktok.com/search?q=" + q, "틱톡에서 찾기")),
    el("li", {}, link("https://www.instagram.com/explore/search/keyword/?q=" + q, "인스타그램에서 찾기")),
    el("li", {}, link("https://www.youtube.com/results?search_query=" + q, "유튜브에서 찾기")));
  return el("details", {}, el("summary", { textContent: trend ? "영상으로 찾아보기" : "현지 반응 영상" }),
    el("p", { className: "note", textContent: trend ? "누르면 검색 결과가 열립니다. 이 사이트가 고른 영상이 아닙니다." : "AI가 영상을 보고 골랐습니다. 영상 속 말이 사실인지는 확인되지 않았습니다." }), list);
}

// 정리노트의 줄. 화살표는 눈에 띄게 하고, 소리로 듣는 사람에게는 '다음'으로 읽어 준다
function points(rows, name) {
  return el("ul", { className: name }, ...rows.map((row) => {
    const li = el("li");
    String(row).split("→").forEach((part, i) => {
      if (i) li.append(" ", el("span", { className: "to", ariaHidden: "true", textContent: "→" }), el("span", { className: "sr", textContent: "다음" }), " ");
      li.append(part.trim());
    });
    return li;
  }));
}

function story(s, broadcasters) {
  const note = Array.isArray(s.note?.core) && s.note.topic ? s.note : null;
  const list = el("ul");
  const names = [...new Set(s.sources.map((x) => x.outlet))];
  for (const name of names) {      // 언론사마다 한 줄. 기사가 여럿이면 올라온 시각마다 원문으로 잇는다
    const mine = s.sources.filter((x) => x.outlet === name).sort((a, b) => (a.time < b.time ? -1 : 1));
    list.append(el("li", {}, el("b", { textContent: name }), ...mine.flatMap((x, i) => [i ? ", " : "", link(x.url, `${clock(x.time)} 원문`.trim())])));
  }
  const node = el("article", {},
    el("h3", {}, el("span", { className: "cat", textContent: `[${s.category}]` }), " " + (note?.topic ?? s.title)));
  if (note) node.append(points(note.core, "core"));
  const at = when(s.added);
  if (at) node.append(el("p", { className: "added", textContent: `${at}${s.before ? " 이전에" : "에"} 추가됨` }));
  if (s.bill_stage) node.append(el("span", { className: "stage", textContent: s.bill_stage }));
  if (names.length === 1) node.append(el("span", { className: "one", textContent: "한 곳만 보도" }));
  node.append(omr(broadcasters, s.sources));
  const more = note ? (note.more?.length ? [points([].concat(note.more), "more")] : []) : (s.summary || "").split(/(?<=다\.)\s+/).filter(Boolean).map((x) => el("p", { textContent: x }));
  if (more.length) node.append(el("details", {}, el("summary", { textContent: "설명 더보기" }), ...more));
  node.append(
    el("details", {}, el("summary", { textContent: `출처 더보기 (${names.slice(0, 3).join(", ")}${names.length > 3 ? ` 외 ${names.length - 3}곳` : ""})` }), list));
  const r = reactions(s);
  if (r) node.append(r);
  return node;
}

// 유행하는 챌린지와 밈. 틱톡과 인스타그램은 순위를 공개하지 않아 유튜브 짧은 영상에서 센 것이다
function trend(name, { list, at }) {
  const rows = list.filter((t) => /^[\w-]{11}$/.test(t.id) && t.tag && t.what).map((t) => {
    const tag = encodeURIComponent(t.tag);
    return el("li", {}, el("b", { textContent: `#${t.tag}` }), el("span", { className: "what", textContent: t.what }),
      el("span", { className: "note", textContent: `이레 동안 찾은 영상 ${Number(t.count)}개, 조회수 합계 ${Number(t.views).toLocaleString("ko-KR")}회` }),
      el("span", { className: "go" }, link("https://www.youtube.com/watch?v=" + t.id, "가장 많이 본 영상"), link("https://www.tiktok.com/tag/" + tag, "틱톡에서 보기"), link(`https://www.instagram.com/explore/tags/${tag}/`, "인스타그램에서 보기")));
  });
  if (!rows.length) throw new Error("비어 있음");
  const node = el("article", {},
    el("h3", {}, el("span", { className: "cat", textContent: "[유행]" }), ` ${name === "국내" ? "한국" : "해외"} 짧은 영상에서 많이 보는 챌린지와 밈 ${rows.length}가지`),
    el("p", { className: "added", textContent: `${when(at)} 기준` }),
    el("ol", { className: "trends" }, ...rows),
    el("details", {}, el("summary", { textContent: "어떻게 골랐나요" }), el("p", { className: "note", textContent: "유튜브 짧은 영상에서 서로 다른 채널 셋 이상이 쓴 해시태그를 조회수 순으로 골랐습니다. 설명은 AI가 대표 영상과 제목을 보고 적었습니다. 틱톡과 인스타그램 링크는 같은 해시태그를 모아 보는 화면이고, 로그인을 요구하거나 영상이 없을 수 있습니다." })));
  node.dataset.id = "trend-" + name;
  return node;
}

function chart(name, list, at) {
  const items = el("ol", {}, ...list.filter((v) => /^[\w-]{11}$/.test(v.id)).map((v) => el("li", {}, link("https://www.youtube.com/watch?v=" + v.id, v.title), ` ${v.channel}${v.views > 0 ? `, 조회수 ${v.views.toLocaleString("ko-KR")}회` : ""}`)));
  const node = el("article", {},
    el("h3", {}, el("span", { className: "cat", textContent: "[유행]" }), ` ${name === "국내" ? "한국" : "미국"} 유튜브 인기 음악 가운데 조회수가 많은 ${items.children.length}개`),
    el("p", { className: "note", textContent: `${clock(at)}에 유튜브의 인기 음악 목록을 보고 정리했습니다.` }),
    el("details", {}, el("summary", { textContent: "목록 보기" }), items));
  node.dataset.id = "chart-" + name;
  return node;
}

// 카테고리 버튼. 그날 뉴스가 있는 것만 보여 주고, 다시 누르거나 '전체'를 누르면 풀린다
function buttons(data) {
  const has = new Set(data.stories.map((s) => s.category));
  if (data.charts || data.trends) has.add("유행");
  if (cat) has.add(cat);
  const names = [...CATS.filter((c) => has.has(c)), ...[...has].filter((c) => !CATS.includes(c))];
  const make = (name) => {
    const b = el("button", { type: "button", textContent: name ?? "전체" });
    b.setAttribute("aria-pressed", name === cat);
    b.addEventListener("click", () => choose(name === cat ? null : name));
    return b;
  };
  $("cats").replaceChildren(make(null), ...names.map(make));
  $("cats").hidden = false;
}

function choose(name) {
  const at = [...$("cats").children].indexOf(document.activeElement);
  cat = name;
  for (const k of Object.keys(places)) delete places[k];
  const one = opened();
  const hits = (r) => count(last, r, cat);
  if (cat && one && !hits(one)) region = REGIONS.reduce((a, b) => (hits(b) > hits(a) ? b : a));   // 펼친 칸에 없으면 그 뉴스가 많은 칸을 편다
  draw(last, false);
  if (at >= 0) $("cats").children[at]?.focus({ preventScroll: true });
  scrollTo(0, 0);
}

const extras = (data, name) => [
  ...(data.trends?.[name]?.list?.length ? attempt(() => trend(name, data.trends[name])) : []),
  ...(data.charts?.[name]?.length ? attempt(() => chart(name, data.charts[name], data.charts.at)) : [])];
const count = (data, name, c) => data.stories.filter((s) => s.region === name && s.category === c).length + (c === "유행" ? extras(data, name).length : 0);

// 누른 칸만 크게 펴고 나머지는 옆에 좁게 세워 둔다. 넓은 화면에서는 처음에 셋 다 펴고, 펼친 칸을 다시 누르면 셋으로 돌아간다.
const opened = () => region ?? (wide.matches ? null : REGIONS[0]);
function layout() {
  const one = opened();
  for (const sec of document.querySelectorAll(".region")) {
    const open = !one || sec.dataset.region === one;
    sec.classList.toggle("open", open);
    sec.querySelector(".list").hidden = !open;
    const b = sec.querySelector("h2 button");
    b.setAttribute("aria-expanded", open);
    b.querySelector(".hint").textContent = one ? "세 칸으로 보기" : "크게 보기";
  }
}

function pick(name) {
  const one = opened();
  const next = name === one ? (wide.matches ? null : name) : name;
  if (next === one) return;
  places[one] = scrollY;
  region = next;
  layout();
  scrollTo(0, places[next] ?? 0);
}

async function getJSON(path) {
  const res = await fetch(path, { cache: "no-cache" });
  if (res.status === 404) return null;
  if (!res.ok) throw new Error("HTTP " + res.status);
  return res.json();
}

const older = () => days.filter((d) => d < current).at(-1);
const newer = () => [...days, today()].filter((d) => d > current).sort()[0];

function arrows() {
  $("prev").disabled = !older();
  $("next").disabled = !newer();
  Object.assign($("pick"), { min: days[0] ?? today(), max: today(), value: current });
}

function empty(text) {
  $("news").className = "";
  $("cats").hidden = true;
  last = null;
  $("news").replaceChildren(el("p", { className: "empty", textContent: text }));
}

async function show(day, refresh = false) {
  const mine = ++turn;
  current = day;
  $("date").textContent = korean(day);
  arrows();
  let data;
  try {
    data = await getJSON(`data/${day}.json`);
    if (data) data = { ...data, stories: (Array.isArray(data.stories) ? data.stories : []).filter((s) => s && typeof s === "object"), broadcasters: Array.isArray(data.broadcasters) ? data.broadcasters : [] };
  } catch {
    if (mine !== turn || refresh) return;
    $("status").textContent = "";
    shown = "";
    return empty("뉴스를 불러오지 못했습니다. 인터넷 연결을 확인하고 새로고침해 주세요.");
  }
  if (mine !== turn) return;
  const key = day + (data?.updated ?? "");
  if (refresh && key === shown) return;
  shown = key;
  const isToday = day === today();
  const late = isToday && data && Date.now() - new Date(data.updated) > 3 * 3600e3;
  $("status").textContent = !data ? "" : data.closed ? "마감된 하루" : `${clock(data.updated)}에 업데이트됨` + (late ? ", 새 소식이 늦어지고 있습니다" : "");
  if (!data?.stories.length) {
    return empty(isToday ? "아직 오늘 올라온 뉴스가 없습니다. 새 소식이 모이면 여기에 나타납니다. 왼쪽 화살표를 누르면 어제 뉴스를 볼 수 있습니다." : "이날은 실린 뉴스가 없습니다.");
  }
  last = data;
  draw(data, refresh);
  if (!refresh) {
    for (const k of Object.keys(places)) delete places[k];
    scrollTo(0, 0);
  }
}

function draw(data, refresh) {
  buttons(data);
  const open = new Set([...document.querySelectorAll("details[open]")].map((d) => d.dataset.key));
  const parts = [];
  for (const name of REGIONS) {
    const list = data.stories.filter((s) => s.region === name);
    const hits = cat ? count(data, name, cat) : 0;
    const button = el("button", { type: "button" }, el("span", {}, name, el("small", { textContent: cat ? `${cat} ${hits}` : list.length, title: cat ? `${cat} ${hits}건` : `뉴스 ${list.length}건` }), el("span", { className: "hint" })));
    button.addEventListener("click", () => pick(name));
    const nodes = list.flatMap((s) => attempt(() => {
      const node = story(s, data.broadcasters);
      node.dataset.id = s.id;
      node.dataset.cat = s.category;
      return node;
    }));
    for (const node of extras(data, name)) {
      node.dataset.cat = "유행";
      const at = nodes.findLastIndex((n) => n.dataset.cat === "유행");
      nodes.splice(at < 0 ? nodes.length : at + 1, 0, node);
    }
    for (const node of nodes) {
      node.querySelectorAll("details").forEach((d, i) => {
        d.dataset.key = node.dataset.id + i;
        d.open = refresh && open.has(d.dataset.key);   // 읽던 중에 갱신돼도 펼친 출처는 그대로 둔다
      });
    }
    const first = nodes.filter((n) => n.dataset.cat === cat), rest = nodes.filter((n) => n.dataset.cat !== cat);
    const body = el("div", { className: "list" }, ...(!nodes.length ? [el("p", { className: "empty", textContent: `이날 실린 ${name} 뉴스가 없습니다.` })]
      : !cat ? nodes
      : [...(first.length ? first : [el("p", { className: "none", textContent: `이날 ${name}에는 ${cat} 뉴스가 없습니다.` })]),
         ...(rest.length ? [el("p", { className: "rest", textContent: "다른 뉴스" }), ...rest] : [])]));
    const sec = el("section", { className: "region" }, el("h2", {}, button), body);
    sec.dataset.region = name;
    parts.push(sec);
  }
  const top = document.querySelector("header").offsetHeight;
  const seen = refresh && scrollY > 0 && [...document.querySelectorAll(".open article")].find((a) => a.getBoundingClientRect().bottom > top);
  const at = seen && [seen.dataset.id, seen.getBoundingClientRect().top];
  $("news").className = "columns";
  $("news").replaceChildren(...parts);
  layout();
  if (at) {      // 갱신으로 위에 새 뉴스가 끼어들어도 읽던 뉴스가 제자리에 있게 한다
    const same = [...document.querySelectorAll(".open article")].find((a) => a.dataset.id === at[0]);
    let tries = 4;     // 화면 밖 뉴스의 높이는 그려진 뒤에야 정해져서 몇 번 나눠 맞춘다
    const keep = () => { scrollBy(0, same.getBoundingClientRect().top - at[1]); if (--tries) requestAnimationFrame(keep); };
    if (same) keep();
  }
}

// 처음 들어오면 안내를 띄운다. 닫으면 닫은 시각을 이 기기에만 적고 24시간 동안 띄우지 않는다
const DAY_MS = 24 * 3600e3;
let closedAt = 0;
function notice() {
  if ($("notice").open) return;
  try { closedAt = Number(localStorage.getItem("notice")) || closedAt; } catch { /* 저장을 막은 브라우저에서는 이 화면에서만 기억한다 */ }
  const age = Date.now() - closedAt;
  if (age >= 0 && age < DAY_MS) return;
  $("notice").showModal();
}
$("notice-close").addEventListener("click", () => $("notice").close());
$("notice").addEventListener("close", () => {
  closedAt = Date.now();
  try { localStorage.setItem("notice", String(closedAt)); } catch { /* 위와 같다 */ }
});

async function loadDays() {
  try { days = ((await getJSON("data/index.json"))?.days ?? []).filter((d) => DAY.test(d)).sort(); } catch { /* 다음 갱신 때 다시 읽는다 */ }
}

async function refresh() {
  if (document.hidden) return;
  notice();
  await loadDays();
  const now = today();
  if (now !== lastToday) {               // 자정이 지나면 새 하루 화면으로 넘어간다
    const wasToday = current === lastToday;
    lastToday = now;
    if (wasToday) return show(now);
  }
  arrows();
  if (current === now || current === days.at(-1)) show(current, true);
}

$("prev").addEventListener("click", () => { const d = older(); if (d) show(d); });
$("next").addEventListener("click", () => { const d = newer(); if (d) show(d); });
$("up").addEventListener("click", () => scrollTo(0, 0));
$("pick").addEventListener("change", (e) => {
  const d = e.target.value;
  if (DAY.test(d) && d <= today()) show(d); else e.target.value = current;
});
addEventListener("keydown", (e) => {
  if (e.target.id === "pick" || $("notice").open) return;
  if (e.altKey || e.ctrlKey || e.metaKey) return;
  if (e.key === "ArrowLeft") $("prev").click();
  if (e.key === "ArrowRight") $("next").click();
});
wide.addEventListener("change", layout);
new ResizeObserver(() => document.documentElement.style.setProperty("--top", `${document.querySelector("header").offsetHeight}px`)).observe(document.querySelector("header"));
document.addEventListener("visibilitychange", refresh);
setInterval(refresh, 60_000);

notice();
await loadDays();
show(current);
