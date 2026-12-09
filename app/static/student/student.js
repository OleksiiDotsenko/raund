// Сторінка учня (ТЗ, частина 1, 9.2: У1 вхід, У2 очікування, У6 перевірка, У7 результат, У9 немає зв'язку).
import { S } from "/static/common/strings.js";
import { answerCode } from "/static/student/code.js";

const app = document.getElementById("app");
const bar = document.getElementById("bar");
const CYR2LAT = { "А": "A", "В": "B", "Е": "E", "К": "K", "М": "M", "Н": "H", "О": "O", "Р": "P", "С": "C", "Т": "T", "Х": "X", "І": "I" };
const normJoin = s => [...String(s || "").replace(/[\s-]/g, "").toUpperCase()].map(ch => CYR2LAT[ch] || ch).join("");

let JOIN = normJoin(decodeURIComponent(location.pathname.split("/")[2] || ""));
let ST = null, offset = 0, synced = false, net = "ok", offlineView = false;
let es = null, esFails = 0, esRetry = null, pollTimer = null, refreshTimer = null;
let idx = 0, confirmSubmit = false, confirmLeave = false, showCode = false, screenKey = "";
const typing = {};                 // поля, у яких ще друкують: задача → { timer, get }
let store = { key: null, data: {}, meta: null, submit: null };
let flushTimer = null, flushDelay = 1000, flushing = null, submitTimer = null, lastCode = "";

// ---------- дрібниці ----------
function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "style") el.style.cssText = v;   // атрибут style заборонено політикою безпеки (CSP), CSSOM — ні
    else el.setAttribute(k, v === true ? "" : String(v));
  }
  for (const kid of kids.flat()) {
    if (kid == null || kid === false) continue;
    el.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  }
  return el;
}
const lsGet = k => { try { return JSON.parse(localStorage.getItem(k) || "null"); } catch { return null; } };
const lsSet = (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* приватне вікно */ } };
const lsDel = k => { try { localStorage.removeItem(k); } catch { /* приватне вікно */ } };
const serverNow = () => Date.now() + offset;

const WAIT_MS = 10000;                 // мовчазне з'єднання телефона — те саме, що його немає
async function api(method, path, body) {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), WAIT_MS);
  let r;
  try {
    r = await fetch(path, {
      method, credentials: "same-origin", cache: "no-store", signal: ctl.signal,
      headers: body ? { "Content-Type": "application/json" } : {},
      body: body ? JSON.stringify(body) : undefined,
    });
  } finally { clearTimeout(timer); }
  let data = null;
  try { data = await r.json(); } catch { /* порожня відповідь */ }
  if (!r.ok) {
    const e = new Error((data && data.error && data.error.message) || S.err.generic);
    e.status = r.status; e.code = data && data.error && data.error.code;
    throw e;
  }
  return data;
}

function setNet(state) {
  net = state;
  const el = document.getElementById("net");
  el.className = "net " + (state === "ok" ? "" : state);
  document.getElementById("net-text").textContent = S.net[state];
  updateLive();
}

async function syncTime() {
  const ds = [];
  for (let i = 0; i < 3; i++) {
    const t0 = Date.now();
    try {
      const { t } = await api("GET", "/api/time");
      ds.push(t * 1000 - (t0 + Date.now()) / 2);
    } catch { break; }
  }
  if (ds.length) { ds.sort((a, b) => a - b); offset = ds[Math.floor(ds.length / 2)]; synced = true; updateLive(); }
}

// ---------- стан ----------
async function load() {
  clearTimeout(refreshTimer);
  try {
    const fresh = await api("GET", `/api/s/${JOIN}/state`);
    ST = fresh;
    offlineView = false;
    if (!synced) { offset = ST.server_time * 1000 - Date.now(); synced = true; }
    setNet("ok");
    syncStore();
    render();
    if (!es && !esRetry) connect();
    if (store.submit) trySubmit();
    if (hasUnsent()) scheduleFlush(0);
  } catch (e) {
    if (e.status === 401) return showJoin(ST ? S.state.moved : "");
    if (e.status === 404) return showHome(S.state.notFound);
    if (!e.status || e.status >= 500 || e.status === 429) {      // немає мережі або сервер перезапускається
      setNet("off");
      if (ST) render(); else if (!restore()) message(S.err.network);
      refreshTimer = setTimeout(load, 5000);
      return;
    }
    message(e.message);
  }
}
// Сторінку відкрито наново без мережі посеред перевірки: завдання й відповіді лежать на пристрої (3.3).
function restore() {
  let found = null;
  try {
    for (const k of Object.keys(localStorage)) {
      const v = k.startsWith(`raund.${JOIN}.`) ? lsGet(k) : null;
      if (v && v.meta && v.meta.tasks && (!found || v.at > found.at)) found = v;
    }
  } catch { /* приватне вікно */ }
  if (!found) return false;
  const m = found.meta;
  offset = m.offset || 0;
  ST = { lesson: { title: m.title, class_label: m.label, accepting: true, status: "open", phase: "check", published: false },
    me: { code: m.code, code_lat: m.codeLat, lesson_id: m.lesson }, attempt: { status: "active" }, result: null, can_start: null,
    check: { tasks: m.tasks, answers: {}, mac_key: m.mac, deadline_at: m.deadline, grace: m.grace } };
  offlineView = true;
  store = { data: {}, submit: null, ...found };
  for (const v of Object.values(store.data)) lastSeq = Math.max(lastSeq, v.seq || 0);
  bar.hidden = false;
  render();
  setNet("off");
  return true;
}
const scheduleRefresh = () => { clearTimeout(refreshTimer); refreshTimer = setTimeout(load, 150); };

function connect() {
  esRetry = null;
  if (es) es.close();
  es = new EventSource(`/api/s/${JOIN}/events`);
  beat();
  es.onopen = () => { esFails = 0; setNet("ok"); stopPoll(); beat(); scheduleRefresh(); };   // що змінилося, поки потоку не було
  es.addEventListener("ping", beat);
  ["lesson.state", "state", "result.ready", "resync", "notice"].forEach(t => es.addEventListener(t, () => { beat(); scheduleRefresh(); }));
  es.onerror = () => {
    es.close(); es = null; esFails++;
    setNet(navigator.onLine === false ? "off" : "retry");
    if (esFails >= 3) startPoll();          // після трьох невдач — опитування раз на 5 секунд
    const delay = esFails >= 3 ? 30000 : [1000, 2000, 4000][esFails - 1];
    clearTimeout(esRetry);
    esRetry = setTimeout(connect, delay);
  };
}
// Сервер озивається раз на 15 секунд. Тиша понад 40 — з'єднання мовчки померло: відкрити наново.
let beatTimer = null;
function beat() {
  clearTimeout(beatTimer);
  beatTimer = setTimeout(() => { if (es) { es.close(); es = null; setNet("retry"); connect(); load(); } }, 40000);
}
function startPoll() { if (!pollTimer) pollTimer = setInterval(load, 5000); }
function stopPoll() { clearInterval(pollTimer); pollTimer = null; }

document.addEventListener("visibilitychange", () => {
  if (!JOIN) return;
  if (document.visibilityState === "visible") { load(); if (!es && ST) connect(); }   // згорнуту сторінку — наздогнати
  else commitTyping();                                                                // набране — зберегти одразу
});
window.addEventListener("pagehide", () => commitTyping());
window.addEventListener("online", () => { if (JOIN) { load(); scheduleFlush(0); } });
window.addEventListener("offline", () => { if (ST) setNet("off"); });

// ---------- відповіді на пристрої ----------
function syncStore() {
  if (offlineView) return;
  const ch = ST.check;
  const key = `raund.${JOIN}.${ST.me.code}`;
  if (store.key !== key) store = { key, data: {}, meta: null, submit: null, ...(lsGet(key) || {}), key };
  if (ch) {
    const again = ch.deadline_at && serverNow() / 1000 < ch.deadline_at;
    store.meta = { tasks: ch.tasks, mac: ch.mac_key, lesson: ST.me.lesson_id, codeLat: ST.me.code_lat, code: ST.me.code,
      title: ST.lesson.title, label: ST.lesson.class_label, deadline: ch.deadline_at, grace: ch.grace, offset };
    for (const [tid, v] of Object.entries(ch.answers || {})) {
      const loc = store.data[tid];
      lastSeq = Math.max(lastSeq, v.seq);     // номери ростуть і тоді, коли годинник цього телефона відстає
      if (!loc || loc.seq <= v.seq) store.data[tid] = { a: v.a, seq: v.seq, sent: true };
    }
    for (const v of Object.values(store.data)) {
      lastSeq = Math.max(lastSeq, v.seq || 0);
      if (v.dead && again) delete v.dead;     // учитель дозволив продовжити — надіслати ще раз
    }
  } else if (ST.attempt && ST.attempt.status === "submitted" && !hasUnsent()) {
    store.data = {}; store.meta = null; store.submit = null;   // усе на сервері: на пристрої нічого не лишаємо
    return lsDel(store.key);
  }
  save();
}
const save = () => { if (store.key) lsSet(store.key, { ...store, at: Date.now() }); };
let lastSeq = 0;
function setAnswer(tid, a) {
  lastSeq = Math.max(Date.now(), lastSeq + 1);
  store.data[tid] = { a, seq: lastSeq, sent: false };
  save();
  updateSaveState();
  scheduleFlush(0);
}
function commitTyping() {                      // не чекати паузи: екран змінюється або сторінку згортають
  for (const tid of Object.keys(typing)) {
    const p = typing[tid];
    delete typing[tid];
    clearTimeout(p.timer);
    setAnswer(tid, p.get());
  }
}
const hasUnsent = () => Object.values(store.data).some(v => !v.sent);
function scheduleFlush(ms) { clearTimeout(flushTimer); flushTimer = setTimeout(flush, ms); }

// Надіслати все, що чекає. Одночасно працює лише одна черга; true — на сервері все, що він узяв.
function flush() {
  if (!flushing) flushing = sendAll().finally(() => { flushing = null; });
  return flushing;
}
async function sendAll() {
  let failed = null;
  for (;;) {
    const next = Object.entries(store.data).find(([, v]) => !v.sent && !v.dead);
    if (!next) break;
    const [tid, v] = next;
    try {
      const r = await api("PUT", `/api/s/${JOIN}/answer`, { task: tid, answer: v.a, seq: v.seq });
      const cur = store.data[tid];
      if (cur && cur.seq === v.seq) {
        if (r.saved) cur.sent = true;
        else { lastSeq = Math.max(lastSeq, r.seq) + 1; cur.seq = lastSeq; }   // номер застарів — надіслати з новішим
      }
    } catch (e) {
      if (!e.status || e.status >= 500 || e.status === 429) { failed = "net"; break; }
      if (e.status === 401) { failed = "code"; break; }
      if (store.data[tid]) store.data[tid].dead = true;   // час вийшов чи перевірку закрито: піде в код відповідей
    }
    save();
  }
  save();
  if (failed === "net") {
    setNet("off");
    flushDelay = Math.min(flushDelay * 2, 15000);   // 1, 2, 4, 8 і далі кожні 15 секунд
    scheduleFlush(flushDelay);
  } else if (failed === "code") {
    load();                                         // код звільнено або він на іншому пристрої
  } else {
    flushDelay = 1000;
    if (net !== "ok" && es) setNet("ok");
  }
  updateSaveState();
  return !failed;
}

async function trySubmit() {
  clearTimeout(submitTimer);
  if (!store.submit) return;
  if (!(await flush())) {                           // спершу відповіді, потім здача
    submitTimer = setTimeout(trySubmit, 4000);
    screenKey = ""; if (ST) render();
    return;
  }
  try {
    await api("POST", `/api/s/${JOIN}/submit`, { idem: store.submit });
    store.submit = null; save();
    confirmSubmit = false;
    load();
  } catch (e) {
    if (!e.status || e.status >= 500 || e.status === 429) { setNet("off"); submitTimer = setTimeout(trySubmit, 4000); }
    else { store.submit = null; save(); load(); }
  }
}

// Спільний комп'ютер: вийти, щоб наступний учень не побачив чужого.
async function leave() {
  try { await api("POST", `/api/s/${JOIN}/leave`, {}); }
  catch (e) { if (!e.status) return setNet("off"); }
  lsDel(store.key);
  store = { key: null, data: {}, meta: null, submit: null };
  if (es) { es.close(); es = null; }
  clearTimeout(esRetry); esRetry = null; stopPoll();
  ST = null; confirmLeave = false; screenKey = "";
  showJoin();
}

// ---------- екрани ----------
const markEl = () => h("span", { class: "mark", "aria-hidden": "true" }, h("i"), h("i"), h("i"));
const brandEl = () => h("p", { class: "brand wordmark" }, markEl(), S.brand);

function message(text, extra) {
  bar.hidden = !ST;
  screenKey = "msg:" + text;
  app.replaceChildren(brandEl(), h("div", { class: "sheet stack" }, h("p", {}, text), extra || null));
}

// Головна сторінка сайта: учень вписує код уроку, продиктований учителем.
function showHome(note) {
  bar.hidden = true;
  screenKey = "home";
  const err = h("p", { class: "alert bad", role: "alert", hidden: !note }, note || "");
  const input = h("input", { type: "text", id: "lesson", autocomplete: "off", autocapitalize: "characters", spellcheck: "false",
    maxlength: "12", placeholder: S.home.placeholder, "aria-describedby": "lesson-hint" });
  const form = h("form", { class: "stack", onsubmit: ev => {
    ev.preventDefault();
    const code = normJoin(input.value);
    if (!code) { err.textContent = S.home.empty; err.hidden = false; return; }
    location.href = "/u/" + encodeURIComponent(code);
  } },
    h("label", { class: "field big-code", for: "lesson" }, S.home.label, input),
    err, h("button", { class: "btn primary wide", type: "submit" }, S.home.button),
    h("p", { class: "note", id: "lesson-hint" }, S.home.hint));
  app.replaceChildren(h("div", { class: "hero" }, brandEl(), h("p", { class: "tagline" }, S.home.tagline)),
    h("div", { class: "sheet stack" }, h("h1", {}, S.home.title), form), foot(true));
  input.focus();
}

const foot = teacher => h("p", { class: "note foot" }, h("a", { href: "/about" }, S.about), teacher ? h("a", { href: "/t/" }, S.teacher) : null);

async function showJoin(note) {
  let info;
  const was = ST && ST.me ? ST.me.code : "";
  if (es) { es.close(); es = null; }
  clearTimeout(esRetry); esRetry = null; stopPoll();
  try { info = await api("GET", `/api/s/${JOIN}/info`); }
  catch (e) {
    if (e.status === 404) return showHome(S.state.notFound);
    message(e.status === 429 ? e.message : S.err.network);
    refreshTimer = setTimeout(load, 5000);
    return;
  }
  JOIN = info.join || JOIN;
  bar.hidden = true;
  if (info.status === "draft") { message(S.state.notOpen, h("p", { class: "muted" }, info.title + " · " + info.class_label)); refreshTimer = setTimeout(load, 5000); return; }
  if (!info.accepting) { ST = null; return message(S.state.closed); }
  if (screenKey === "join" && document.getElementById("code")) return;   // не губити набраний код
  ST = null;
  screenKey = "join";
  const err = h("p", { class: "alert bad", role: "alert", hidden: !note }, note || "");
  const input = h("input", { type: "text", id: "code", autocomplete: "off", autocapitalize: "characters",
    spellcheck: "false", maxlength: "8", placeholder: S.join.placeholder, "aria-describedby": "code-hint" });
  const btn = h("button", { class: "btn primary wide", type: "submit" }, S.join.button);
  const form = h("form", { class: "stack", onsubmit: async ev => {
    ev.preventDefault();
    const code = input.value.trim();
    if (!code) { err.textContent = S.join.empty; err.hidden = false; return; }
    btn.disabled = true;
    try { await api("POST", `/api/s/${JOIN}/join`, { code }); await load(); }
    catch (e) { err.textContent = e.status ? e.message : S.err.network; err.hidden = false; btn.disabled = false; }
  } },
    h("label", { class: "field big-code", for: "code" }, S.join.label, input),
    err, btn, h("p", { class: "note", id: "code-hint" }, S.join.hint));
  if (was) input.value = was;
  app.replaceChildren(
    brandEl(),
    h("div", { class: "sheet stack" },
      h("div", {}, h("p", { class: "eyebrow" }, S.join.lesson), h("h1", {}, info.title), h("p", { class: "muted" }, info.class_label)),
      form), foot(false));
  input.focus();
}

function pickScreen() {
  const L = ST.lesson, A = ST.attempt;
  if (ST.result && ST.result.entry) return "entry";
  if (ST.result) return "result";
  if (ST.check) return "check";
  if (ST.can_start) return "start";
  if (A && A.status === "submitted") return "submitted";
  if (!L.accepting) return "closed";
  if (L.phase === "after" && !A) return "after";
  return "wait";
}

function render() {
  bar.hidden = false;
  document.getElementById("who").textContent = `${ST.me.code} · ${ST.lesson.class_label}`;
  const scr = pickScreen();
  if (scr !== "check") commitTyping();
  const key = scr === "check" ? `check:${ST.check.tasks.map(t => t.id).join(",")}:${idx}:${confirmSubmit}:${showCode}:${!!store.submit}` : `${scr}:${showCode}:${confirmLeave}:${JSON.stringify([ST.result, ST.levels, ST.lesson.published, ST.can_start])}`;
  if (key === screenKey) { updateLive(); return; }
  screenKey = key;
  const head = h("div", {}, h("p", { class: "eyebrow" }, ST.lesson.title));
  if (scr === "check") return renderCheck();
  const out = leaveRow();
  if (scr === "result") return app.replaceChildren(head, renderResult(), codePanel(), out);
  if (scr === "entry") return app.replaceChildren(head, h("div", { class: "sheet" }, h("p", {}, S.state.entry)), codePanel(), out);
  if (scr === "start") return app.replaceChildren(head, h("div", { class: "sheet stack" }, h("h2", {}, S.start.title),
    h("p", {}, S.start.text(ST.can_start.minutes)), h("button", { class: "btn primary wide", type: "button", onclick: async ev => {
      ev.currentTarget.disabled = true;
      try { await api("POST", `/api/s/${JOIN}/start`, {}); } catch (e) { if (!e.status) setNet("off"); }
      screenKey = ""; load();
    } }, S.start.button(ST.can_start.minutes))), out);
  if (scr === "submitted") return app.replaceChildren(head, h("div", { class: "sheet stack" },
    h("h2", {}, S.state.submitted), h("p", { class: "muted" }, ST.lesson.published ? S.state.deferred : S.state.submittedHint)), codePanel(), out);
  if (scr === "closed") return app.replaceChildren(head, h("div", { class: "sheet" }, h("p", {}, S.state.closed)), out);
  if (scr === "after") return app.replaceChildren(head, h("div", { class: "sheet" }, h("p", {}, S.state.afterCheck)), out);
  app.replaceChildren(head, h("div", { class: "sheet stack" }, h("h2", {}, `${S.state.waitTitle}: ${ST.me.code}`),
    h("p", { class: "muted" }, S.state.wait)), ST.levels ? renderLevels(ST.levels) : "", out);
}

function leaveRow() {
  if (!confirmLeave) return h("p", { class: "note foot" }, h("button", { class: "btn quiet small", type: "button", onclick: () => { confirmLeave = true; render(); } }, S.leave.button),
    h("a", { href: "/about" }, S.about));
  return h("div", { class: "alert stack", role: "alert" }, h("p", {}, S.leave.sure), h("div", { class: "row" },
    h("button", { class: "btn", type: "button", onclick: leave }, S.leave.yes),
    h("button", { class: "btn quiet", type: "button", onclick: () => { confirmLeave = false; render(); } }, S.leave.no)));
}

// Карта рівнів до перевірки (М-02): від третього до першого, у кожному — ознаки й тест.
function renderLevels(L) {
  const next = L.base == null ? null : Math.min(L.base + 1, 3);
  const done = n => L.base != null && n <= L.base;
  return h("section", { class: "stack" }, h("h2", {}, S.levels.title), h("div", { class: "ladder", style: `--fill:${[0, 12, 55, 100][L.base || 0]}%` }, L.items.slice().reverse().map(x =>
    h("div", { class: "sheet stack level" + (x.n === next && next !== L.base ? " next" : "") + (done(x.n) ? " done" : "") },
      h("div", { class: "row spread" }, h("h3", {}, h("span", { class: `lv lv${x.n}` }, String(x.n)), " ", x.name),
        x.n === next && next !== L.base ? h("span", { class: "chip pen" }, S.levels.next)
          : x.n === L.base ? h("span", { class: "chip good" }, S.levels.base)
          : done(x.n) ? h("span", { class: "chip" }, S.levels.done) : null),
      h("ul", { class: "plain" }, x.criteria.map(c => h("li", {}, c.test ? h("b", { class: "test" }, S.levels.test + " ") : null, c.text)))))));
}

// Три сходинки результату: заповнено до рівня, база позначена рискою.
function climb(level, base) {
  const steps = [1, 2, 3].map(n => h("span", { class: "step" + (n <= level ? " on" : "") + (n === base ? " base" : "") + (base != null && n > base && n <= level ? " new" : ""),
    style: `--i:${n}` }, h("b", {}, String(n))));
  return h("div", { class: "climb", role: "img", "aria-label": S.result.ladder(level, base) }, steps);
}

function renderResult() {
  const R = ST.result;
  const rose = R.base != null && R.level > R.base ? R.level - R.base : 0;
  const box = h("div", { class: "sheet stack result" + (rose ? " up" : "") }, h("p", { class: "eyebrow" }, S.result.title),
    h("div", { class: "result-head" }, h("div", { class: "stack" },
      h("p", { class: "result-level" }, S.result.level(R.level), R.base != null ? h("small", {}, S.result.was(R.base)) : null),
      h("p", { class: "muted" }, S.result.names[R.level]),
      rose ? h("p", { class: "rose" }, S.result.rose(rose)) : R.base != null && R.level === R.base && R.level > 0 ? h("p", { class: "chip" }, S.result.kept) : null),
      climb(R.level, R.base)));
  if (R.unmet && R.unmet.criteria.length) {
    box.append(h("div", { class: "stack" }, h("p", {}, h("b", {}, S.result.unmet(R.unmet.level))),
      h("ul", { class: "plain" }, R.unmet.criteria.map(c => h("li", {}, c)))));
    if (R.unmet.advice.length) box.append(h("p", {}, h("b", {}, S.result.advice + " "), R.unmet.advice.join(" ")));
  }
  if (R.this_time != null && R.this_time < R.level) box.append(h("p", { class: "note" }, S.result.thisTime(R.this_time)));
  box.append(h("p", { class: "note" }, R.retake ? S.result.retake : S.result.top));
  return box;
}

// ---------- перевірка ----------
function renderCheck() {
  const tasks = ST.check.tasks;
  if (idx >= tasks.length) idx = tasks.length - 1;
  const t = tasks[idx];
  const timer = h("span", { class: "timer", id: "timer" });
  const dots = h("div", { class: "dots", role: "list" }, tasks.map((x, i) => h("button", {
    class: "dot" + (answered(x) ? " filled" : "") + (i === idx ? " cur" : ""), type: "button", role: "listitem",
    "aria-label": S.check.task(i + 1, tasks.length), onclick: () => { commitTyping(); idx = i; confirmSubmit = false; render(); },
  }, String(i + 1))));
  const card = h("div", { class: "sheet stack", id: "task" },
    h("div", { class: "row spread" }, h("span", { class: "chip pen" }, t.prev ? S.check.prev : S.check.level(t.level)),
      h("span", { class: "note" }, S.check.task(idx + 1, tasks.length))),
    h("p", { class: "prompt" }, t.prompt), widget(t),
    h("p", { class: "save-state", id: "save-state", "aria-live": "polite" }));
  const last = idx === tasks.length - 1;
  const nav = h("div", { class: "nav" },
    h("button", { class: "btn", type: "button", disabled: idx === 0, onclick: () => { commitTyping(); idx--; confirmSubmit = false; render(); } }, S.check.back),
    last ? h("button", { class: "btn primary", type: "button", disabled: !!store.submit, onclick: () => { commitTyping(); confirmSubmit = true; render(); } }, S.check.submit)
      : h("button", { class: "btn primary", type: "button", onclick: () => { commitTyping(); idx++; render(); } }, S.check.next));
  const parts = [h("div", { class: "row spread" }, h("p", { class: "eyebrow" }, S.check.title), timer), dots, card, nav];
  if (store.submit) {
    parts.push(h("div", { class: "alert stack", role: "alert" }, h("p", {}, S.check.submitWaits),
      h("button", { class: "btn", type: "button", onclick: () => { clearTimeout(submitTimer); store.submit = null; confirmSubmit = false; save(); screenKey = ""; render(); } }, S.check.submitCancel)));
  } else if (confirmSubmit) {
    const n = tasks.filter(x => !answered(x)).length;
    parts.push(h("div", { class: "alert stack", role: "alert" }, h("p", {}, n ? S.check.unfilled(n) : S.check.allDone),
      h("div", { class: "row" },
        h("button", { class: "btn primary", type: "button", onclick: () => {
          store.submit = store.submit || (crypto.randomUUID ? crypto.randomUUID() : String(Math.random()).slice(2));
          save(); trySubmit();
        } }, n ? S.check.submitSure : S.check.submit),
        h("button", { class: "btn", type: "button", onclick: () => { confirmSubmit = false; render(); } }, S.check.cancel))));
  }
  parts.push(h("div", { id: "offline" }), codePanel());
  app.replaceChildren(...parts);
  lockIfOver();
  updateLive();
  const ask = app.querySelector(".alert .btn");
  if ((confirmSubmit || store.submit) && ask) ask.scrollIntoView({ block: "nearest" });
}

const timeOver = () => !!(ST && ST.check && ST.check.deadline_at && serverNow() / 1000 >= ST.check.deadline_at);
function lockIfOver() {                        // 0:00 — далі лише те, що вже в дорозі
  if (!timeOver()) return;
  commitTyping();
  document.querySelectorAll("#task input, #task textarea, #task select, #task button").forEach(x => { x.disabled = true; });
}

const cur = t => (store.data[t.id] ? store.data[t.id].a : null);
function answered(t) {
  const a = cur(t);
  if (a == null) return false;
  if (Array.isArray(a) && (t.type === "result" || t.type === "explain")) return a.some(x => String(x || "").trim());
  if (Array.isArray(a)) return a.some(x => x != null);
  return String(a).trim() !== "";
}

function typed(tid, get) {
  if (typing[tid]) clearTimeout(typing[tid].timer);
  typing[tid] = { get, timer: setTimeout(() => { delete typing[tid]; setAnswer(tid, get()); }, 500) };
}
function typedNow(t, get, same) {                  // поле залишено: зберегти, якщо щось змінилося
  if (typing[t.id]) { clearTimeout(typing[t.id].timer); delete typing[t.id]; }
  if (!same()) setAnswer(t.id, get());
}

function widget(t) {
  const a = cur(t);
  if (t.type === "single" || t.type === "multi") {
    const multi = t.type === "multi";
    const sel = new Set(multi ? a || [] : a == null ? [] : [a]);
    const boxes = t.options.map((o, i) => {
      const el = h("input", { type: multi ? "checkbox" : "radio", name: "opt-" + t.id, checked: sel.has(i) });
      el.addEventListener("change", () => {
        if (multi) setAnswer(t.id, boxes.map((b, j) => (b.checked ? j : -1)).filter(j => j >= 0));
        else setAnswer(t.id, i);
      });
      return el;
    });
    return h("fieldset", { class: "stack plainset" }, h("legend", { class: "note" }, multi ? S.check.chooseMany : S.check.choose),
      h("div", { class: "opts" }, t.options.map((o, i) => h("label", { class: "opt" }, boxes[i], h("span", {}, o)))));
  }
  if (t.type === "input") {
    const inp = h("input", { type: "text", value: a || "", "aria-label": S.check.answer, autocomplete: "off" });
    inp.addEventListener("input", () => typed(t.id, () => inp.value));
    inp.addEventListener("blur", () => typedNow(t, () => inp.value, () => (cur(t) || "") === inp.value));
    return inp;
  }
  if (t.type === "match") {
    const val = Array.isArray(a) ? a.slice() : t.left.map(() => null);
    return h("div", {}, t.left.map((l, i) => {
      const s = h("select", { "aria-label": l },
        h("option", { value: "" }, S.check.matchPick),
        t.right.map((r, j) => h("option", { value: String(j), selected: val[i] === j }, r)));
      s.addEventListener("change", () => { val[i] = s.value === "" ? null : Number(s.value); setAnswer(t.id, val.slice()); updateDots(); });
      return h("div", { class: "match-row" }, h("span", {}, l), s);
    }));
  }
  if (t.type === "order") {
    const ord = Array.isArray(a) ? a.slice() : t.options.map((_, i) => i);
    const move = (i, d) => {
      const j = i + d;
      if (j < 0 || j >= ord.length) return;
      [ord[i], ord[j]] = [ord[j], ord[i]];
      setAnswer(t.id, ord.slice());
      fill();
      const b = box.querySelectorAll(".order-row")[j].querySelectorAll("button");      // фокус лишається на тому самому рядку
      (b[d < 0 ? 0 : 1].disabled ? b[d < 0 ? 1 : 0] : b[d < 0 ? 0 : 1]).focus();
    };
    const box = h("div", { class: "stack" });
    const fill = () => box.replaceChildren(...ord.map((oi, i) => h("div", { class: "order-row" }, h("b", {}, `${i + 1}.`), h("span", {}, t.options[oi]),
      h("button", { class: "btn", type: "button", "aria-label": `${S.check.up}: ${t.options[oi]}`, disabled: i === 0, onclick: () => move(i, -1) }, "↑"),
      h("button", { class: "btn", type: "button", "aria-label": `${S.check.down}: ${t.options[oi]}`, disabled: i === ord.length - 1, onclick: () => move(i, 1) }, "↓"))));
    fill();
    return h("div", { class: "stack" }, h("p", { class: "note" }, S.check.orderHint), box);
  }
  // result / explain — частини; відповідь завдання — завжди всі його поля разом
  const vals = Array.isArray(a) ? a : [];
  const fields = [];
  const get = () => fields.map(f => f.value);
  const same = () => (cur(t) == null ? get().every(x => !x) : JSON.stringify(cur(t)) === JSON.stringify(get()));
  return h("div", { class: "stack" }, (t.parts || []).map((p, i) => {
    const field = p.kind === "explain"
      ? h("textarea", { "aria-label": p.ask || S.check.explain, placeholder: S.check.explain })
      : h("input", { type: "text", inputmode: p.kind === "number" ? "decimal" : "text", autocomplete: "off", autocapitalize: "off",
        spellcheck: "false", "aria-label": p.ask || S.check.answer, placeholder: p.kind === "number" ? S.check.number : S.check.text });
    field.value = vals[i] || "";
    fields.push(field);
    field.addEventListener("input", () => typed(t.id, get));
    field.addEventListener("blur", () => typedNow(t, get, same));
    if (p.kind !== "number") return h("label", { class: "part" }, p.ask ? h("span", { class: "ask" }, p.ask) : null, field);
    // на цифровій клавіатурі iPhone немає мінуса — для нього кнопка
    const sign = h("button", { class: "btn sign", type: "button", "aria-label": S.check.sign, onclick: () => {
      const v = field.value.trim();
      field.value = /^[-−–]/.test(v) ? v.slice(1) : "-" + v;
      typedNow(t, get, same);
      field.focus();
    } }, "±");
    return h("div", { class: "part" }, p.ask ? h("span", { class: "ask" }, p.ask) : null, h("div", { class: "num" }, field, sign));
  }));
}

function updateDots() {
  if (!ST || !ST.check) return;
  document.querySelectorAll(".dot").forEach((d, i) => d.classList.toggle("filled", answered(ST.check.tasks[i])));
}

function updateSaveState() {
  updateDots();
  const el = document.getElementById("save-state");
  if (!el || !ST || !ST.check) return;
  const t = ST.check.tasks[idx];
  const v = t && store.data[t.id];
  if (!v) { el.textContent = ""; el.className = "save-state"; return; }
  const [cls, text] = v.dead ? ["bad", S.check.rejected] : v.sent ? ["ok", S.check.saved]
    : net === "ok" ? ["", S.check.saving] : ["wait", S.check.waiting];
  el.className = "save-state " + cls;
  el.textContent = text;
}

// ---------- код відповідей ----------
function needCode() {
  const m = store.meta;
  if (!m || !hasUnsent() || (ST && !ST.lesson.accepting)) return false;
  if (showCode) return true;
  return m.deadline && serverNow() / 1000 > m.deadline + (m.grace || 60);
}

function codePanel() {
  const box = h("div", { id: "codepanel" });
  fillCodePanel(box);
  return box;
}

function fillCodePanel(box) {
  box.replaceChildren();
  if (!needCode()) return;
  const m = store.meta;
  // лише те, чого сервер ще не підтвердив; мить — за тим самим відліком, що й номери відповідей
  const answers = Object.fromEntries(Object.entries(store.data).filter(([, v]) => !v.sent).map(([k, v]) => [k, v.a]));
  let code;
  try { code = answerCode(m.lesson, m.codeLat, m.tasks, answers, m.mac, Math.max(Date.now(), lastSeq)); } catch { return; }
  const out = h("p", { class: "codebox", id: "codetext" }, code);
  const msg = h("p", { class: "note", "aria-live": "polite" });
  box.append(h("div", { class: "sheet stack" }, h("h3", {}, S.offline.title), h("p", {}, S.offline.codeIntro), out,
    h("div", { class: "row" }, h("button", { class: "btn primary", type: "button", onclick: async () => {
      try { await navigator.clipboard.writeText(code); msg.textContent = S.offline.copied; }
      catch { const r = document.createRange(); r.selectNodeContents(out); const s = getSelection(); s.removeAllRanges(); s.addRange(r); msg.textContent = S.offline.copyFail; }
    } }, S.offline.copy)), msg, h("p", { class: "note" }, S.offline.codeNote)));
}

function updateLive() {
  const tm = document.getElementById("timer");
  if (tm && ST && ST.check && ST.check.deadline_at) {
    const left = Math.max(0, Math.round(ST.check.deadline_at - serverNow() / 1000));
    tm.textContent = `${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}`;
    tm.classList.toggle("low", left <= 60);
    if (left === 0 && !document.getElementById("timeup")) {
      const task = document.getElementById("task");
      if (task) task.prepend(h("p", { class: "alert", id: "timeup", role: "alert" }, S.check.timeUp));
      lockIfOver();
    }
  }
  const off = document.getElementById("offline");
  const offKey = `${net}:${hasUnsent()}:${showCode}`;
  if (off && off.dataset.key !== offKey) {          // перебудовувати лише коли стан змінився
    off.dataset.key = offKey;
    off.replaceChildren();
    if (net !== "ok" && hasUnsent()) {
      off.append(h("div", { class: "alert stack" }, h("p", {}, S.offline.work),
        h("button", { class: "btn", type: "button", onclick: () => { showCode = !showCode; screenKey = ""; render(); } },
          showCode ? S.offline.hideCode : S.offline.showCode)));
    }
  }
  const cp = document.getElementById("codepanel");
  const codeSig = needCode() ? JSON.stringify(Object.entries(store.data).map(([k, v]) => [k, v.seq, !!v.sent])) : "";
  if (cp && codeSig !== lastCode) { lastCode = codeSig; fillCodePanel(cp); }
  updateSaveState();
}
setInterval(() => { if (ST) updateLive(); }, 1000);

// ---------- службовий сценарій: оболонка сторінки працює й без мережі (3.3) ----------
if ("serviceWorker" in navigator && window.isSecureContext) {
  navigator.serviceWorker.register("/u/sw.js", { scope: "/u/" }).catch(() => {});
}

// Сторінка на екрані — код тримає цей пристрій, навіть якщо учень лише думає (Ф-05).
setInterval(() => {
  if (ST && document.visibilityState === "visible" && net === "ok" && ST.lesson.accepting) {
    api("POST", `/api/s/${JOIN}/ping`, {}).catch(() => {});
  }
}, 15000);

// Недописане з давніх уроків на спільному комп'ютері не лишається.
try {
  for (const k of Object.keys(localStorage)) {
    if (!k.startsWith("raund.")) continue;
    const v = lsGet(k);
    if (!v || !v.at || Date.now() - v.at > 9 * 864e5) lsDel(k);
  }
} catch { /* приватне вікно */ }

if (JOIN) { syncTime(); load(); } else showHome();
