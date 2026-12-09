// Кабінет і пульт учителя (ТЗ, частина 1, 9.3; етап 1 — перевірка).
const app = document.getElementById("app");
const nav = document.getElementById("nav");
let ME = null;

// ---------- дрібниці ----------
function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? "" : String(v));
  }
  for (const kid of kids.flat()) {
    if (kid == null || kid === false) continue;
    el.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  }
  return el;
}
async function api(method, path, body) {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), 15000);
  let r;
  try {
    r = await fetch(path, { method, credentials: "same-origin", cache: "no-store", signal: ctl.signal,
      headers: body !== undefined ? { "Content-Type": "application/json" } : {},
      body: body !== undefined ? JSON.stringify(body) : undefined });
  } catch { throw new Error("Немає зв'язку із сервером. Спробуйте ще раз."); }
  finally { clearTimeout(timer); }
  let data = null;
  try { data = await r.json(); } catch { /* */ }
  if (!r.ok) {
    const e = new Error((data && data.error && data.error.message) || (r.status >= 500 ? "Сервер перезапускається. Спробуйте за кілька секунд." : `Помилка ${r.status}`));
    e.status = r.status; e.code = data && data.error && data.error.code;
    throw e;
  }
  return data;
}
function toast(msg) {
  const t = h("div", { class: "toast", role: "status" }, msg);
  document.body.append(t);
  setTimeout(() => t.remove(), 3200);
}
async function act(fn, ok) {
  try { const r = await fn(); if (ok) toast(ok); return r; }
  catch (e) { toast(e.message); if (e.status === 401) loggedOut(); else if (e.code === "rev_conflict") refreshLesson(); return null; }
}
const once = fn => async ev => {            // форму надсилає одне натискання, хоч би скільки разів клацнули
  ev.preventDefault();
  const b = ev.submitter;
  if (b && b.disabled) return;
  if (b) b.disabled = true;
  try { await fn(ev); } finally { if (b) b.disabled = false; }
};
const fmtT = ts => (ts ? new Date(ts * 1000).toLocaleTimeString("uk-UA", { hour: "2-digit", minute: "2-digit" }) : "—");
const fmtD = ts => (ts ? new Date(ts * 1000).toLocaleDateString("uk-UA", { day: "2-digit", month: "2-digit" }) : "—");
const fmtDur = s => (s == null ? "—" : `${Math.floor(s / 60)} хв ${String(s % 60).padStart(2, "0")} с`);
const lv = n => h("span", { class: "lv " + (n == null ? "" : "lv" + n) }, n == null ? "–" : String(n));
const pl = (n, one, few, many) => { const a = n % 10, b = n % 100; return a === 1 && b !== 11 ? one : a >= 2 && a <= 4 && (b < 12 || b > 14) ? few : many; };
const nPl = (n, one, few, many) => `${n} ${pl(n, one, few, many)}`;
const nPupils = n => nPl(n, "учень", "учні", "учнів");
const CHECK_TEXT = { auto: "рахується сама", rounds: "пояснення вирішуєте ви", draft: "чернетка" };
const TYPE = { single: "вибір одного", multi: "вибір кількох", input: "коротка відповідь", match: "відповідність", order: "послідовність", result: "зроби й введи результат", explain: "пояснення словами" };
const SCEN = { check: "Урок-перевірка", entry: "Вхідна перевірка", retake: "Повторна спроба" };
const STATUS = { draft: "чернетка", open: "відкрито", closed: "доперевірка", archived: "архів" };
const COND = { progress: "поступ", usual: "звичайна" };
const KIND = { lesson: "урок", entry: "вхідна", retake: "повторна", makeup: "доперевірка" };
const SRC = { online: "з пристрою", code: "код із чату", manual: "вручну", print: "з паперу" };
const TABLE = { teacher: "учителів", class: "класів", student: "кодів", topic: "тем", lesson: "уроків", attempt: "спроб", answer: "відповідей", topic_progress: "зведень" };
const LEVEL_NAME = ["початковий", "середній", "достатній", "високий"];
const sheet = (...kids) => h("section", { class: "sheet stack" }, ...kids);

// ---------- маршрути ----------
window.addEventListener("hashchange", route);
document.getElementById("logout").addEventListener("click", async () => {
  await api("POST", "/api/t/logout", {}).catch(() => {});
  ME = null; nav.hidden = true; location.hash = "#/"; route();
});

async function route() {
  stopLive();
  const p = (location.hash || "#/").slice(2).split("/");
  try {
    if (!ME) {
      const me = await api("GET", "/api/t/me");
      if (me.setup) return setupPage(me);
      ME = me; nav.hidden = false;
    }
    if (p[0] === "class") return await classPage(+p[1]);
    if (p[0] === "topic") return await topicPage(+p[1]);
    if (p[0] === "lesson" && p[1] === "new") return await newLesson();
    if (p[0] === "lesson") return await lessonPage(+p[1]);
    if (p[0] === "admin") return await adminPage();
    return await home();
  } catch (e) {
    if (e.status === 401) return loggedOut();
    app.replaceChildren(h("p", { class: "alert bad" }, e.message), h("p", {}, h("a", { class: "btn", href: "#/" }, "До кабінету")));
  }
}
function loggedOut() {
  stopLive();
  ME = null; nav.hidden = true;
  loginPage();
}

// ---------- вхід ----------
function loginPage() {
  const err = h("p", { class: "alert bad", hidden: true, role: "alert" });
  const login = h("input", { type: "text", autocomplete: "username", required: true });
  const pw = h("input", { type: "password", autocomplete: "current-password", required: true });
  app.replaceChildren(h("div", { class: "narrow stack" }, h("h1", {}, "Вхід учителя"),
    h("form", { class: "sheet stack", onsubmit: async ev => {
      ev.preventDefault();
      try { await api("POST", "/api/t/login", { login: login.value, password: pw.value }); ME = null; route(); }
      catch (e) { err.textContent = e.message; err.hidden = false; }
    } }, h("label", { class: "field" }, "Логін", login), h("label", { class: "field" }, "Пароль", pw), err,
      h("button", { class: "btn primary", type: "submit" }, "Увійти"))));
  login.focus();
}

function setupPage(me) {
  if (!me.local) {
    app.replaceChildren(h("div", { class: "narrow sheet stack" }, h("h1", {}, "Платформу ще не налаштовано"),
      h("p", {}, "Обліковий запис власника створюють командою на сервері: python -m raund.cli create-owner.")));
    return;
  }
  const err = h("p", { class: "alert bad", hidden: true, role: "alert" });
  const login = h("input", { type: "text", autocomplete: "username", required: true, minlength: "3" });
  const pw = h("input", { type: "password", autocomplete: "new-password", required: true, minlength: "10" });
  const pw2 = h("input", { type: "password", autocomplete: "new-password", required: true, minlength: "10" });
  app.replaceChildren(h("div", { class: "narrow stack" }, h("h1", {}, "Перший запуск"),
    h("p", { class: "muted" }, "Створіть обліковий запис власника. Це можна зробити лише з цього комп'ютера й лише один раз. Сім тем «Раунду» завантажаться самі."),
    h("form", { class: "sheet stack", onsubmit: async ev => {
      ev.preventDefault();
      if (pw.value !== pw2.value) { err.textContent = "Паролі не збігаються"; err.hidden = false; return; }
      try { await api("POST", "/api/t/setup", { login: login.value, password: pw.value }); ME = null; location.hash = "#/"; route(); }
      catch (e) { err.textContent = e.message; err.hidden = false; }
    } }, h("label", { class: "field" }, "Логін", login),
      h("label", { class: "field" }, "Пароль", h("span", { class: "hint" }, "щонайменше 10 знаків"), pw),
      h("label", { class: "field" }, "Пароль ще раз", pw2), err,
      h("button", { class: "btn primary", type: "submit" }, "Створити й увійти"))));
  login.focus();
}

// ---------- кабінет ----------
let importNote = null;        // підсумок останнього завантаження теми
async function home() {
  const [lessons, classes, topics] = await Promise.all([api("GET", "/api/t/lessons"), api("GET", "/api/t/classes"), api("GET", "/api/t/topics")]);
  const label = h("input", { type: "text", placeholder: "напр. 8-А", required: true, maxlength: "40" });
  const year = h("input", { type: "text", value: "2026/27", required: true, maxlength: "12" });
  const n = h("input", { type: "number", value: "24", min: "0", max: "60" });
  const prefix = h("input", { type: "text", value: "А", maxlength: "1" });
  const file = h("input", { type: "file", accept: "application/json,.json" });
  const impOut = h("div", { class: "stack" });
  file.addEventListener("change", async () => {
    const f = file.files[0];
    if (!f) return;
    let pack;
    try { pack = JSON.parse(await f.text()); } catch { return toast("Це не файл JSON"); }
    const r = await act(() => api("POST", "/api/t/topics/import", pack));
    if (r) { importNote = { title: pack.title || pack.id, version: r.version, validation: r.validation }; home(); }
  });
  if (importNote) impOut.append(h("p", {}, h("b", {}, importNote.title), ` — збережено, версія ${importNote.version}.`), validationBox(importNote.validation));
  app.replaceChildren(
    h("div", { class: "row spread" }, h("h1", {}, "Кабінет"), h("a", { class: "btn primary", href: "#/lesson/new" }, "Новий урок")),
    h("div", { class: "grid2" },
      sheet(h("h2", {}, "Уроки"), lessons.length ? h("div", { class: "list" }, lessons.map(l => h("a", { href: `#/lesson/${l.id}` },
        h("span", {}, h("b", {}, `${l.class_label} · ${l.topic_title}`), h("br"), h("span", { class: "note" }, `${SCEN[l.scenario] || l.scenario} · ${COND[l.condition]} · створено ${fmtD(l.created_at)}`)),
        h("span", { class: "chip " + (l.status === "open" ? "good" : l.status === "closed" ? "warn" : "") }, STATUS[l.status])))) :
        h("p", { class: "muted" }, "Уроків ще немає. Спершу створіть клас.")),
      h("div", { class: "stack" },
        sheet(h("h2", {}, "Класи"), classes.length ? h("div", { class: "list" }, classes.map(c => h("a", { href: `#/class/${c.id}` },
          h("span", {}, h("b", {}, c.label), " ", h("span", { class: "note" }, c.year)), h("span", { class: "note" }, `${nPl(c.n, "код", "коди", "кодів")}${c.archived ? " · архів" : ""}`)))) :
          h("p", { class: "muted" }, "Класів ще немає."),
          h("details", {}, h("summary", {}, "Новий клас"), h("form", { class: "stack", onsubmit: once(async () => {
            const r = await act(() => api("POST", "/api/t/classes", { label: label.value, year: year.value, codes: +n.value, prefix: prefix.value }), "Клас створено");
            if (r) location.hash = `#/class/${r.id}`;
          }) }, h("div", { class: "grid2" }, h("label", { class: "field" }, "Назва", label), h("label", { class: "field" }, "Навчальний рік", year),
            h("label", { class: "field" }, "Скільки кодів", n), h("label", { class: "field" }, "Літера кодів", h("span", { class: "hint" }, "лише однакова в кирилиці й латиниці: А В Е К М Н О Р С Т Х І"), prefix)),
          h("button", { class: "btn primary", type: "submit" }, "Створити клас")))),
        sheet(h("h2", {}, "Теми"), h("div", { class: "list" }, topics.map(t => h("a", { href: `#/topic/${t.id}` },
          h("span", {}, h("b", {}, t.title), h("br"), h("span", { class: "note" }, `${t.grade} · версія ${t.version}`)),
          h("span", { class: "chip " + (t.status === "auto" ? "good" : t.status === "rounds" ? "warn" : "bad") }, CHECK_TEXT[t.status] || t.status_text)))),
          h("p", { class: "note" }, "«рахується сама» — рівень визначає сервер; «пояснення вирішуєте ви» — відповіді словами потрапляють у вашу чергу на пульті."),
          h("div", { class: "row" }, h("button", { class: "btn", type: "button", title: "Минулі уроки лишаються зі своєю версією теми", onclick: async () => {
            const r = await act(() => api("POST", "/api/t/topics/sync", {}));
            if (r) { toast(r.updated.length ? `Оновлено: ${r.updated.join("; ")}` : "Усі теми вже найновіші"); home(); }
          } }, "Оновити теми з комплекту")),
          h("label", { class: "field" }, "Завантажити тему з файла", h("span", { class: "hint" }, "файл JSON, вивантажений звідси; та сама тема отримає нову версію"), file), impOut))));
}

function validationBox(v) {
  return h("div", { class: "stack" },
    h("p", {}, h("span", { class: "chip " + (v.status === "auto" ? "good" : v.status === "rounds" ? "warn" : "bad") }, v.status_text)),
    v.problems.length ? h("div", { class: "alert bad" }, h("b", {}, "Що не так:"), h("ul", {}, v.problems.map(x => h("li", {}, x)))) : null,
    v.warnings.length ? h("div", { class: "alert" }, h("b", {}, "Зверніть увагу:"), h("ul", {}, v.warnings.map(x => h("li", {}, x)))) : null);
}

// ---------- клас ----------
async function classPage(id) {
  const d = await api("GET", `/api/t/classes/${id}`);
  const C = d.class;
  const label = h("input", { type: "text", value: C.label, maxlength: "40" });
  const year = h("input", { type: "text", value: C.year, maxlength: "12" });
  const stair = h("input", { type: "checkbox", checked: d.params.staircase });
  const dbase = h("select", {}, [0, 1, 2, 3].map(x => h("option", { value: String(x), selected: d.params.default_base === x }, String(x))));
  const ret = h("input", { type: "date", value: C.retention_until, required: true });
  const addN = h("input", { type: "number", value: "1", min: "1", max: "60" });
  const addP = h("input", { type: "text", value: "А", maxlength: "1" });
  const del = h("input", { type: "text", placeholder: C.label });
  const progBox = h("div", { class: "stack" });
  const topicSel = h("select", {}, h("option", { value: "" }, "— тема —"), d.topics.map(t => h("option", { value: String(t.id) }, t.title)));
  topicSel.addEventListener("change", async () => {
    if (!topicSel.value) return progBox.replaceChildren();
    const P = await api("GET", `/api/t/classes/${id}/progress?topic=${topicSel.value}`);
    progBox.replaceChildren(h("div", { class: "scroll-x" }, h("table", {},
      h("thead", {}, h("tr", {}, h("th", {}, "Код"), h("th", {}, "База зараз"), P.lessons.map(l => h("th", {}, `${fmtLessonHead(l)}`)), h("th", {}, "Кращий"), h("th", {}, "У журнал"))),
      h("tbody", {}, P.rows.map(r => h("tr", {}, h("td", { class: "mono" }, r.code), h("td", { title: r.base_note }, String(r.base)),
        r.levels.map(x => h("td", {}, x == null ? "—" : String(x))), h("td", {}, r.best == null ? "—" : lv(r.best)), h("td", {}, r.best_name)))))),
      h("p", { class: "note" }, "Рівні 0–3 відповідають початковому, середньому, достатньому й високому рівням навчальних досягнень. Наведіть на базу — побачите, з чого вона склалася."));
  });
  app.replaceChildren(
    h("div", { class: "row spread" }, h("div", {}, h("p", { class: "eyebrow" }, "Клас"), h("h1", {}, `${C.label} · ${C.year}`)),
      h("div", { class: "row" }, h("a", { class: "btn", href: `/api/t/classes/${id}/print/codes`, target: "_blank", rel: "noopener" }, "Друк карток кодів"),
        h("a", { class: "btn", href: `/api/t/classes/${id}/export` }, "Усі дані класу (JSON)"))),
    h("div", { class: "grid2" },
      sheet(h("h2", {}, `Коди (${d.students.filter(s => s.active).length})`),
        h("div", { class: "codes" }, d.students.map(s => h("div", { class: "code-cell" + (s.active ? "" : " off") }, h("b", {}, s.code),
          h("span", { class: "st" }, s.last_seen ? `востаннє ${fmtD(s.last_seen)} ${fmtT(s.last_seen)}` : "ще не входив"),
          h("div", { class: "row" },
            h("button", { class: "btn quiet small", type: "button", onclick: async () => { await act(() => api("PATCH", `/api/t/students/${s.id}`, { active: !s.active })); classPage(id); } }, s.active ? "вимкнути" : "увімкнути"),
            s.last_seen ? h("button", { class: "btn quiet small", type: "button", title: "Учень зможе ввійти з іншого пристрою", onclick: () => act(() => api("POST", `/api/t/students/${s.id}/release`, {}), "Код звільнено") }, "звільнити") : null)))),
        h("details", {}, h("summary", {}, "Додати коди"), h("form", { class: "row", onsubmit: once(async () => {
          const r = await act(() => api("POST", `/api/t/classes/${id}/codes`, { n: +addN.value, prefix: addP.value }));
          if (r) { toast("Додано: " + r.codes.join(", ")); classPage(id); }
        }) }, h("label", { class: "field" }, "Скільки", addN), h("label", { class: "field" }, "Літера", addP), h("button", { class: "btn", type: "submit" }, "Додати")))),
      h("div", { class: "stack" },
        sheet(h("h2", {}, "Зведення за темою"), h("p", { class: "note" }, "База, рівні за уроками, кращий рівень і рівень навчальних досягнень."),
          d.topics.length ? topicSel : h("p", { class: "muted" }, "Уроків із цим класом ще не було."), progBox),
        sheet(h("h2", {}, "Уроки класу"), d.lessons.length ? h("div", { class: "list" }, d.lessons.map(l => h("a", { href: `#/lesson/${l.id}` },
          h("span", {}, `${fmtD(l.created_at)} · ${l.title}`), h("span", { class: "note" }, `${SCEN[l.scenario] || l.scenario} · ${STATUS[l.status]}`)))) : h("p", { class: "muted" }, "Ще немає.")),
        sheet(h("h2", {}, "Налаштування"), h("form", { class: "stack", onsubmit: async ev => {
          ev.preventDefault();
          await act(() => api("PATCH", `/api/t/classes/${id}`, { label: label.value, year: year.value, retention_until: ret.value,
            params: { staircase: stair.checked, default_base: +dbase.value } }), "Збережено");
          classPage(id);
        } }, h("div", { class: "grid2" }, h("label", { class: "field" }, "Назва", label), h("label", { class: "field" }, "Рік", year)),
          h("label", { class: "row" }, stair, "Правило «сходинки»: вищий рівень зараховується, лише якщо виконано й нижчі"),
          h("label", { class: "field" }, "База, якщо попередніх результатів немає", dbase),
          h("label", { class: "field" }, "Детальні дані зберігаються до", h("span", { class: "hint" }, "далі лишаються тільки зведення за темами"), ret),
          h("p", { class: "note" }, "Зміна правил не перераховує минулих уроків сама: на пульті уроку є «Перерахувати»."),
          h("div", { class: "row" }, h("button", { class: "btn primary", type: "submit" }, "Зберегти"),
            h("button", { class: "btn", type: "button", onclick: async () => { await act(() => api("PATCH", `/api/t/classes/${id}`, { archived: !C.archived })); classPage(id); } }, C.archived ? "Повернути з архіву" : "В архів")))),
        sheet(h("h2", {}, "Видалити клас"), h("p", { class: "note" }, "Разом з усіма уроками, відповідями й зведеннями. Спершу вивантажте дані (кнопка вгорі)."),
          h("form", { class: "row", onsubmit: async ev => {
            ev.preventDefault();
            const r = await act(() => api("DELETE", `/api/t/classes/${id}`, { confirm: del.value }), "Клас видалено");
            if (r) location.hash = "#/";
          } }, h("label", { class: "field" }, `Впишіть «${C.label}»`, del), h("button", { class: "btn danger", type: "submit" }, "Видалити назавжди"))))));
}
const fmtLessonHead = l => `${l.date} ${l.scenario === "retake" ? "повт." : l.scenario === "entry" ? "вх." : ""}`.trim();

// ---------- тема ----------
async function topicPage(id) {
  const d = await api("GET", `/api/t/topics/${id}`);
  const P = d.pack;
  const crit = {};
  (P.levels || []).forEach(L => (L.criteria || []).forEach(c => { crit[c.id] = c.text; }));
  app.replaceChildren(
    h("div", { class: "row spread" }, h("div", {}, h("p", { class: "eyebrow" }, `Тема · ${P.grade || ""} · версія ${d.topic.version}`), h("h1", {}, P.title)),
      h("div", { class: "row" }, h("a", { class: "btn", href: `/api/t/topics/${id}/export` }, "Вивантажити JSON"),
        h("button", { class: "btn quiet", type: "button", onclick: () => {
          const dlg = dialog(h("h3", {}, "Видалити тему?"), h("p", {}, `«${P.title}» зникне з усіма версіями. Тему, з якою вже були уроки, видалити не можна.`),
            h("div", { class: "row" }, h("button", { class: "btn danger", type: "button", onclick: async () => { const r = await act(() => api("DELETE", `/api/t/topics/${id}`, {}), "Тему видалено"); dlg.close(); if (r) location.hash = "#/"; } }, "Видалити"),
              h("button", { class: "btn quiet", type: "button", onclick: () => dlg.close() }, "Скасувати")));
        } }, "Видалити"))),
    sheet(validationBox(d.validation), d.topic.origin ? h("p", { class: "note" }, `Походження: ${d.topic.origin}`) : null,
      P.note ? h("p", { class: "note" }, P.note) : null),
    h("div", { class: "grid3" }, (P.levels || []).map(L => sheet(h("h3", {}, `${L.n}. ${L.name || ""}`),
      h("ul", { class: "plain" }, (L.criteria || []).map(c => h("li", {}, c.test ? h("b", {}, "ТЕСТ ") : null, c.text, h("span", { class: "note" }, ` · ${c.id}`))))))),
    sheet(h("h2", {}, "Особиста перевірка"), h("p", { class: "note" }, `${(P.check && P.check.minutes) || 8} хв · завдань: ${((P.check && P.check.tasks) || []).length}`),
      ((P.check && P.check.tasks) || []).map(t => h("div", { class: "task-def stack" },
        h("p", {}, h("b", {}, `${t.id} · ${t.prev ? "з попередніх тем" : "рівень " + t.level} · ${TYPE[t.type] || t.type}`)), h("p", {}, t.prompt),
        t.parts ? h("ul", { class: "plain" }, t.parts.map(p => h("li", {}, p.ask || "", h("span", { class: "note" }, ` → ${p.criterion}${p.answer ? (p.answer.expr ? " · формула " + p.answer.expr : p.answer.oneof ? " · " + p.answer.oneof.join(" / ") : "") : " · вирішує вчитель"}`)))) : null,
        t.options ? h("ol", {}, t.options.map((o, i) => h("li", {}, o, (t.type === "single" && t.answer === i) || (t.type === "multi" && t.answer.includes(i)) ? " ✓" : ""))) : null,
        t.criterion ? h("p", { class: "note" }, `перевіряє ${t.criterion}: ${crit[t.criterion] || ""}`) : null))),
    h("div", { class: "grid2" },
      sheet(h("h2", {}, "Ролі й раунди"), h("ul", { class: "plain" }, Object.entries(P.roles || {}).map(([k, r]) => h("li", {}, h("b", {}, r.name), ` — ${r.product}`))),
        h("ol", {}, (P.rounds || []).map(r => h("li", {}, r.task)))),
      sheet(h("h2", {}, "Рубрика рецензента"), h("ol", {}, (P.rubric || []).map(r => h("li", {}, r.text))))),
    sheet(h("h2", {}, "Версії"), h("p", { class: "note" }, "Урок запам'ятовує версію, з якою його проведено."),
      h("p", {}, d.versions.map(v => `v${v.version} · ${fmtD(v.created_at)}`).join("  ·  "))));
}

// ---------- новий урок ----------
async function newLesson() {
  const [classes, topics] = await Promise.all([api("GET", "/api/t/classes"), api("GET", "/api/t/topics")]);
  const cls = h("select", { required: true }, classes.filter(c => !c.archived).map(c => h("option", { value: String(c.id) }, `${c.label} · ${c.year}`)));
  const top = h("select", { required: true }, topics.map(t => h("option", { value: String(t.id), disabled: t.status === "draft" }, `${t.title} (${t.grade}) — ${CHECK_TEXT[t.status] || t.status_text}`)));
  const radios = (name, items, val) => h("div", { class: "stack" }, items.map(([v, text, dis]) => h("label", { class: "row" },
    h("input", { type: "radio", name, value: v, checked: v === val, disabled: dis }), text)));
  const scen = radios("scen", [["check", "Урок-перевірка: учні входять, ви відкриваєте перевірку"], ["entry", "Вхідна перевірка — без оцінки, лише задає базу"],
    ["retake", "Повторна спроба — зараховується кращий результат"]], "check");
  const cond = radios("cond", [["progress", "поступ — бали за поступ кожного"], ["usual", "звичайна — учні не бачать бази й балів за поступ"]], "progress");
  const minutes = h("input", { type: "number", min: "3", max: "30", placeholder: "з теми" });
  const warn = h("p", { class: "alert", hidden: true }, "У цій темі перевірка — відкриті запитання зі сторінки «Раунд»: кожну ознаку вирішуєте ви (до дев'яти рішень на учня), а частину ознак з відповіді не видно. Рівень рахується сам лише в темах «рахується сама».");
  const showWarn = () => { const t = topics.find(x => String(x.id) === top.value); warn.hidden = !t || t.status === "auto"; };
  top.addEventListener("change", showWarn);
  const auto = topics.find(x => x.status === "auto");
  if (auto) top.value = String(auto.id);
  const makeup = h("input", { type: "number", min: "0", max: "7", value: "7" });
  if (!classes.length || !topics.length) {
    app.replaceChildren(sheet(h("p", {}, "Спершу створіть клас і переконайтеся, що є теми."), h("a", { class: "btn", href: "#/" }, "До кабінету")));
    return;
  }
  app.replaceChildren(h("h1", {}, "Новий урок"), h("form", { class: "sheet stack", onsubmit: once(async () => {
    const val = n => (document.querySelector(`input[name=${n}]:checked`) || {}).value;
    const params = { makeup_days: +makeup.value };
    if (minutes.value) params.check_minutes = +minutes.value;
    const r = await act(() => api("POST", "/api/t/lessons", { class_id: +cls.value, topic_id: +top.value, scenario: val("scen"), condition: val("cond"), params }));
    if (r) location.hash = `#/lesson/${r.id}`;
  }) }, h("div", { class: "grid2" }, h("label", { class: "field" }, "Клас", cls), h("label", { class: "field" }, "Тема", top)), warn,
    h("fieldset", { class: "stack" }, h("legend", {}, "Сценарій"), scen), h("fieldset", { class: "stack" }, h("legend", {}, "Умова заміру"), cond),
    h("div", { class: "grid2" }, h("label", { class: "field" }, "Тривалість перевірки, хв", h("span", { class: "hint" }, "7–10; порожньо — як у темі"), minutes),
      h("label", { class: "field" }, "Вікно доперевірки, днів", h("span", { class: "hint" }, "до наступного уроку класу, але не довше семи днів"), makeup)),
    h("button", { class: "btn primary", type: "submit" }, "Створити урок")));
  showWarn();
}

// ---------- пульт уроку ----------
function newLive() {
  return { id: null, es: null, esTimer: null, refresh: null, poll: null, tick: null, st: null, sigs: {}, confirm: null, minutes: null,
    headKey: "", queue: [], items: [], hidden: new Set(), undo: null, mode: "task" };
}
let live = newLive();
let pressed = false;          // поки кнопку натиснуто, екран не перебудовується — натиск не «зникає»
addEventListener("pointerdown", () => { pressed = true; }, true);
for (const t of ["pointerup", "pointercancel"]) addEventListener(t, () => { pressed = false; }, true);

function stopLive() {
  if (live.es) live.es.close();
  clearTimeout(live.refresh); clearTimeout(live.esTimer); clearInterval(live.poll); clearInterval(live.tick);
  document.removeEventListener("keydown", queueKeys);
  live = newLive();
}

async function lessonPage(id) {
  live.id = id;
  app.replaceChildren(h("div", { id: "c-head" }), h("div", { id: "c-bar" }), h("div", { id: "c-link" }), h("div", { id: "c-grid" }),
    h("div", { id: "c-queue" }), h("div", { id: "c-results" }), toolsSection(id), h("div", { id: "c-exports" }));
  await refreshLesson(true);
  if (live.id !== id) return;
  connectLive();
  live.poll = setInterval(refreshLesson, 10000);
  live.tick = setInterval(tickTimers, 1000);
  document.addEventListener("keydown", queueKeys);
}
function connectLive() {
  const id = live.id;
  if (!id) return;
  if (live.es) live.es.close();
  const es = live.es = new EventSource(`/api/t/lessons/${id}/events`);
  es.onopen = () => scheduleRefresh();
  ["lesson.state", "presence", "check.progress", "result.ready", "resync"].forEach(t => es.addEventListener(t, scheduleRefresh));
  es.onerror = () => {                 // після перезапуску сервера (502) браузер сам не повернеться
    es.close();
    if (live.es === es) { live.es = null; clearTimeout(live.esTimer); live.esTimer = setTimeout(connectLive, 4000); }
  };
}
function scheduleRefresh() { clearTimeout(live.refresh); live.refresh = setTimeout(refreshLesson, 300); }

async function refreshLesson(first) {
  const id = live.id;
  if (!id) return;
  let st;
  try { st = await api("GET", `/api/t/lessons/${id}`); }
  catch (e) {
    if (live.id !== id) return;
    if (e.status === 401) return loggedOut();
    if (first === true) throw e;
    return offline(true);
  }
  if (live.id !== id) return;                 // поки чекали відповіді, відкрили іншу сторінку
  offline(false);
  live.st = st;
  if (pressed) return scheduleRefresh();
  // перебудовувати лише ті частини, що змінилися
  const changed = (k, v) => { const j = JSON.stringify(v); if (live.sigs[k] === j) return false; live.sigs[k] = j; return true; };
  renderHead(st);
  if (changed("link", [st.lesson.accepting, st.link, phaseOf(st.lesson) > 1])) renderLink(st);
  if (changed("grid", [st.lesson.status, st.students.map(x => [x.code, x.marked, x.online, x.joined, x.taken_over, x.knock, x.allowed, Math.floor((st.server_time - (x.last_seen || 0)) / 60), x.attempt && [x.attempt.status, x.attempt.answered, x.attempt.level, x.attempt.pending, x.attempt.deadline_at, x.attempt.started]])])) renderGrid(st);
  if (changed("results", [st.lesson.accepting, st.lesson.condition, st.lesson.published_at, st.students.map(x => x.attempt)])) renderResults(st);
  if (changed("exports", [st.lesson.phase, st.lesson.published_at, st.counts.final, st.counts.submitted])) renderExports(st);
  if (changed("queue", [st.counts.pending, st.counts.offline, st.students.map(s => (s.attempt ? `${s.attempt.pending}/${s.attempt.offline_state}/${s.attempt.level}` : ""))])) renderQueue(st);
}
// Перебудувати частину екрана, не гублячи фокуса й прокрутки таблиць.
function rebuild(box, ...nodes) {
  const active = box.contains(document.activeElement) ? document.activeElement.dataset.k : null;
  const left = [...box.querySelectorAll(".scroll-x")].map(x => x.scrollLeft);
  box.replaceChildren(...nodes);
  box.querySelectorAll(".scroll-x").forEach((x, i) => { x.scrollLeft = left[i] || 0; });
  if (active) { const el = [...box.querySelectorAll("[data-k]")].find(x => x.dataset.k === active); if (el) el.focus({ preventScroll: true }); }
}

// Пульт не має мовчки показувати старий стан: учитель бачить, що зв'язку немає.
function offline(on) {
  let el = document.getElementById("c-offline");
  if (on && !el) {
    el = h("p", { class: "alert bad", id: "c-offline", role: "alert" }, `Немає зв'язку із сервером. На екрані — стан на ${fmtT(live.st ? live.st.server_time : Date.now() / 1000)}; урок на сервері триває, сторінки учнів зберігають відповіді самі.`);
    app.prepend(el);
  } else if (!on && el) el.remove();
}

function phaseOf(L) {
  if (L.status === "draft") return 0;
  if (L.phase === "join") return 1;
  if (L.phase === "check") return 2;
  return 3;
}
const setText = (id, text) => { const el = document.getElementById(id); if (el && el.textContent !== text) el.textContent = text; };
const setShown = (id, on) => { const el = document.getElementById(id); if (el) el.hidden = !on; };
const codesOf = f => live.st.students.filter(f).map(s => s.code);
const post = (path, body, ok) => act(() => api("POST", `/api/t/lessons/${live.id}${path}`, body || {}), ok).then(r => { refreshLesson(); return r; });
function ask(key) { live.confirm = live.confirm === key ? null : key; renderHead(live.st); }

// Шапка будується наново лише тоді, коли змінився етап уроку; числа оновлюються на місці.
function renderHead(st) {
  const L = st.lesson, c = st.counts;
  const key = JSON.stringify([L.status, L.phase, !!L.published_at, live.confirm, st.unpublished_before && st.unpublished_before.id, c.attempts > 0, L.makeup_until, live.confirm ? [c.pending_students, c.offline, c.working, c.joined] : 0]);
  if (key !== live.headKey) { live.headKey = key; buildHead(st); }
  setText("k-joined", `${c.joined}/${c.students}`);
  setText("k-done", String(c.submitted));
  setText("b-open-check", `Відкрити перевірку для ${c.joined}`);
  setText("k-pending", `чекають рішення: ${nPupils(c.pending_students)}`); setShown("k-pending", c.pending_students > 0);
  setText("k-offline", `коди з чату: ${c.offline}`); setShown("k-offline", c.offline > 0);
  setText("k-knocks", `просяться з іншого пристрою: ${codesOf(s => s.knock).join(", ")}`); setShown("k-knocks", c.knocks > 0);
  const ph = phaseOf(L);
  const missing = ph === 1 || ph === 2 ? codesOf(s => s.active && !s.joined && s.marked !== "absent") : [];
  const working = ph === 2 || (ph === 3 && !L.published_at) ? codesOf(s => s.attempt && s.attempt.status === "active" && s.attempt.started) : [];
  const parts = [missing.length && missing.length < c.students ? `Не ввійшли: ${missing.join(", ")}` : "", working.length ? `Ще працюють: ${working.join(", ")}` : ""].filter(Boolean);
  setText("k-who", parts.join(" · ")); setShown("k-who-row", parts.length > 0);
  tickTimers();
}

function buildHead(st) {
  const L = st.lesson, c = st.counts, ph = phaseOf(L);
  const late = st.unpublished_before && ph < 3 && L.scenario !== "entry" ? h("p", { class: "alert" }, "Результати попереднього уроку цієї теми ще не оприлюднено, тож базу з нього не враховано. ",
    h("a", { href: `#/lesson/${st.unpublished_before.id}` }, `Відкрити урок ${fmtD(st.unpublished_before.at)}`), " — або пізніше натисніть тут «Перерахувати».") : null;
  document.getElementById("c-head").replaceChildren(h("section", { class: "sheet stack" },
    h("div", { class: "row spread" }, h("div", {}, h("p", { class: "eyebrow" }, `${st.class.label} · ${L.scenario_text} · умова «${L.condition_text}»`), h("h1", {}, st.topic.title)),
      h("span", { class: "chip " + (L.status === "open" ? "good" : L.status === "closed" ? "warn" : "") }, STATUS[L.status] + (L.status === "closed" && L.makeup_until ? ` до ${fmtD(L.makeup_until)}` : ""))),
    h("div", { class: "phase-strip" }, ["Чернетка", "Вхід", "Перевірка", "Підсумок"].map((x, i) => h("span", { class: i === ph ? "on" : "" }, x))), late));

  const actions = h("div", { class: "row" });
  const btn = (text, cls, onclick, id) => h("button", { class: "btn " + cls, type: "button", onclick, id }, text);
  const rev = () => live.st.lesson.rev;
  if (L.status === "draft") actions.append(btn("Відкрити урок", "primary", () => post("/open", { rev: rev() }, "Урок відкрито")));
  if (L.status === "open" && L.phase === "join" && !L.published_at) {
    const m = h("input", { type: "number", min: "3", max: "30", value: String(live.minutes || L.params.check_minutes), "aria-label": "Тривалість перевірки, хвилин", class: "mono minutes" });
    m.addEventListener("input", () => { live.minutes = m.value; });
    actions.append(h("label", { class: "row" }, "Перевірка, хв", m), btn(`Відкрити перевірку для ${c.joined}`, "primary", () => {
      const now = live.st.counts;
      if (now.joined < now.students * 0.6) return ask("open-check");
      return post("/check/open", { rev: rev(), minutes: +m.value || undefined }, "Перевірку відкрито");
    }, "b-open-check"));
  }
  if (L.phase === "check") actions.append(btn("Закрити перевірку зараз", "", () => ask("close-check")));
  if ((L.phase === "after" || c.attempts > 0) && L.phase !== "check" && !L.published_at && L.status !== "archived") actions.append(btn("Оприлюднити результати", "primary", () => ask("publish")));
  if (L.published_at && L.status === "open") actions.append(btn("Закрити урок", "", () => ask("close-lesson")));
  if (L.status === "closed") actions.append(btn("Закрити доперевірку зараз", "quiet", () => ask("close-makeup")));
  if ((L.status === "draft" || L.status === "open") && !L.published_at && L.phase !== "check" && !c.attempts) actions.append(btn("Скасувати урок", "quiet", () => ask("cancel")));

  document.getElementById("c-bar").replaceChildren(h("section", { class: "sheet stack bar-live" },
    h("div", { class: "row spread" },
      h("div", { class: "row" }, L.phase === "check" ? h("span", { class: "timer-big", id: "c-timer" }) : null,
        h("span", { class: "kpi", id: "k-joined" }), h("span", { class: "note" }, "увійшло"), h("span", { class: "kpi", id: "k-done" }), h("span", { class: "note" }, "здали"),
        h("button", { class: "chip warn chip-btn", type: "button", id: "k-pending", onclick: toQueue }), h("button", { class: "chip warn chip-btn", type: "button", id: "k-offline", onclick: toQueue }),
        h("button", { class: "chip bad chip-btn", type: "button", id: "k-knocks", onclick: () => document.getElementById("c-grid").scrollIntoView({ behavior: "smooth" }) }),
        L.published_at ? h("span", { class: "chip good" }, `оприлюднено ${fmtT(L.published_at)}`) : null),
      actions),
    h("div", { class: "row note", id: "k-who-row", hidden: true }, h("span", { id: "k-who" }), h("button", { class: "btn quiet small", type: "button", onclick: () => copy(document.getElementById("k-who").textContent) }, "Скопіювати")),
    confirmBox(st)));
}
const toQueue = () => document.getElementById("c-queue").scrollIntoView({ behavior: "smooth" });
async function copy(text) { try { await navigator.clipboard.writeText(text); toast("Скопійовано"); } catch { toast("Не вдалося скопіювати"); } }

// Незворотне — лише з окремою кнопкою підтвердження.
function confirmBox(st) {
  const L = st.lesson, c = st.counts, key = live.confirm;
  if (!key) return null;
  const rev = () => live.st.lesson.rev;
  const run = fn => () => { live.confirm = null; return fn(); };
  const box = (text, ...buttons) => h("div", { class: "alert stack", role: "alert" }, text.map(x => h("p", {}, x)),
    h("div", { class: "row" }, buttons.map(([label, cls, fn]) => h("button", { class: "btn " + cls, type: "button", onclick: run(fn) }, label)),
      h("button", { class: "btn quiet", type: "button", onclick: () => { live.confirm = null; renderHead(live.st); } }, "Скасувати")));
  const working = codesOf(s => s.attempt && s.attempt.status === "active" && s.attempt.started);
  if (key === "open-check") return box([`Увійшло ${c.joined} із ${c.students}. Хто ввійде пізніше, дістане завдання одразу й матиме свій повний час.`],
    ["Відкрити зараз", "primary", () => post("/check/open", { rev: rev(), minutes: +(live.minutes || L.params.check_minutes) }, "Перевірку відкрито")]);
  if (key === "close-check") return box([working.length ? `Ще працюють: ${working.join(", ")}.` : "Усі, хто почав, уже здали.", "Час закінчиться зараз для всіх; відповіді, що в дорозі, сервер прийме ще хвилину."],
    ["Так, закрити", "primary", () => post("/check/close", { rev: rev() }, "Перевірку закрито")]);
  if (key === "publish") {
    const wait = c.pending_students + c.offline;
    const pub = mode => () => post("/publish", { rev: rev(), pending: mode }, "Результати оприлюднено");
    const notes = [working.length ? `Ще працюють: ${working.join(", ")} — їхній результат з'явиться після здачі.` : "", "Кожен учень одразу побачить свій рівень. Скасувати оприлюднення не можна."].filter(Boolean);
    if (!wait) return box(notes, ["Оприлюднити", "primary", pub("defer")]);
    return box([`Є рішення, що чекають: ${[c.pending_students ? `пояснення — ${nPupils(c.pending_students)}` : "", c.offline ? `коди з чату — ${c.offline}` : ""].filter(Boolean).join(", ")}. Як бути?`, ...notes],
      ["Вирішити зараз", "primary", () => { renderHead(live.st); toQueue(); }], ["Оприлюднити; ці учні отримають результат пізніше", "", pub("defer")], ["Оприлюднити, не зараховуючи їх", "", pub("fail")]);
  }
  if (key === "close-lesson") return box([`Відкриється вікно доперевірки на ${nPl(L.params.makeup_days, "день", "дні", "днів")} (до наступного уроку класу). Хто пропустив, зможе почати перевірку сам.`],
    ["Так, закрити урок", "primary", async () => { const r = await post("/close", { rev: rev() }, "Урок закрито, доперевірку відкрито"); if (r && r.backup === false) toast("Копія бази не зробилась: перевірте місце на диску"); }]);
  if (key === "close-makeup") return box(["Хто ще не пройшов доперевірки, уже не пройде."], ["Так, закрити", "primary", () => post("/archive", {}, "Доперевірку закрито")]);
  if (key === "cancel") return box(["Урок піде в архів без результатів."], ["Так, скасувати урок", "danger", () => post("/archive", {}, "Урок скасовано")]);
  return null;
}

function tickTimers() {
  const st = live.st;
  const el = document.getElementById("c-timer");
  if (!st || !el || !st.lesson.check_ends_at) return;
  if (live.driftOf !== st.server_time) { live.driftOf = st.server_time; live.drift = Date.now() / 1000 - st.server_time; }
  const left = Math.max(0, Math.round(st.lesson.check_ends_at - (Date.now() / 1000 - live.drift)));
  el.textContent = `${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}`;
}

function renderLink(st) {
  const L = st.lesson;
  const box = document.getElementById("c-link");
  if (!L.accepting) return box.replaceChildren();
  const body = h("div", { class: "linkbox" },
    h("img", { src: `/api/t/lessons/${L.id}/qr.svg?r=${L.join_code}`, alt: "QR-код посилання для учнів" }),
    h("div", { class: "stack" }, h("p", { class: "url" }, st.link),
      h("p", {}, "Код уроку: ", h("span", { class: "joincode" }, L.join_code)),
      h("div", { class: "row" }, h("button", { class: "btn", type: "button", onclick: () => copy(st.link) }, "Скопіювати посилання"),
        h("a", { class: "btn", href: st.screen, target: "_blank", rel: "noopener" }, "Екран для класу ↗"),
        h("a", { class: "btn quiet", href: st.link, target: "_blank", rel: "noopener" }, "Відкрити як учень")),
      h("p", { class: "note" }, "У Zoom або на проєкторі показуйте «Екран для класу»: на ньому немає ні рівнів, ні балів, ні кодів учнів.")));
  box.replaceChildren(h("section", { class: "sheet" }, h("details", { open: phaseOf(L) < 2 }, h("summary", {}, "Посилання для учнів"), body)));
}

function stateOf(s, L) {
  if (s.marked === "absent") return ["", s.attempt ? "відсутній · відповіді скасовано" : "відсутній"];
  if (s.knock) return ["knock", "проситься з іншого пристрою"];
  if (s.allowed) return ["idle", "чекаю на новому пристрої"];
  const a = s.attempt;
  if (a && a.level != null && (a.status === "submitted")) return ["on", `рівень ${a.level}`];
  if (a && a.status === "submitted") return ["on", a.pending ? "здав · чекає рішення" : "здав"];
  if (a && a.status === "active" && a.started) return [s.online ? "on" : "idle", `${a.answered} із ${a.total}`];
  if (a && a.status === "active") return ["idle", L.phase === "check" ? "ще не отримав завдань" : "може почати пізніше"];
  if (!s.joined) return ["", "не ввійшов"];
  if (s.online) return ["on", "на зв'язку"];
  const ago = s.last_seen ? Math.round((live.st.server_time - s.last_seen) / 60) : null;
  return ["idle", ago == null ? "згорнув сторінку" : ago < 1 ? "щойно був на сторінці" : `на сторінці ${ago} хв тому`];
}

function renderGrid(st) {
  const box = document.getElementById("c-grid");
  const L = st.lesson;
  if (L.status === "draft") return box.replaceChildren();
  const studs = st.students.filter(s => s.active || s.attempt);
  rebuild(box, h("section", { class: "sheet stack" },
    h("div", { class: "row spread" }, h("h2", {}, "Коди"), h("span", { class: "note" }, "Натисніть код, щоб позначити відсутнім, пустити з іншого пристрою або побачити відповіді.")),
    h("div", { class: "codes" }, studs.map(s => {
      const [cls, text] = stateOf(s, L);
      const a = s.attempt;
      const bar = h("div", { class: "bar-prog" }, h("i"));
      if (a && a.total) bar.firstChild.style.width = `${Math.round((a.answered / a.total) * 100)}%`;
      return h("button", { class: "code-cell" + (s.marked === "absent" ? " off" : "") + (s.knock ? " knock" : ""), type: "button", "data-k": "code-" + s.id, title: s.taken_over ? "Код перейшов на інший пристрій" : "",
        onclick: () => presenceMenu(s.id) },
        h("b", {}, s.code, s.taken_over ? " ⇄" : ""), h("span", { class: "st" }, h("span", { class: "dot-st " + cls }), text), a && a.total ? bar : null);
    }))));
}

function dialog(...kids) {
  const dlg = h("dialog", {}, h("div", { class: "stack" }, ...kids));
  dlg.addEventListener("close", () => dlg.remove());
  document.body.append(dlg);
  if (dlg.showModal) dlg.showModal(); else dlg.setAttribute("open", "");
  return dlg;
}

function presenceMenu(sid) {
  const L = live.st.lesson;
  const s = live.st.students.find(x => x.id === sid);
  if (!s) return;
  const done = async (fn, ok) => { await act(fn, ok); dlg.close(); refreshLesson(); };
  const mark = v => () => done(() => api("PUT", `/api/t/lessons/${L.id}/presence`, { student_id: s.id, marked: v }));
  const dlg = dialog(h("h3", {}, `Код ${s.code}`),
    s.knock ? h("p", { class: "alert" }, "Хтось вводить цей код з іншого пристрою. Якщо це той самий учень (розрядився телефон, інший браузер) — пустіть; попередній пристрій код відпустить.") : null,
    s.taken_over ? h("p", { class: "alert" }, "Код перейшов на інший пристрій. Якщо це не той учень — позначте його відсутнім: відповіді під цим кодом буде скасовано.") : null,
    h("div", { class: "row" },
      s.joined || s.attempt ? h("button", { class: "btn" + (s.knock ? " primary" : ""), type: "button", onclick: () => done(() => api("POST", `/api/t/lessons/${L.id}/students/${s.id}/allow`, {}), `${s.code}: можна входити з іншого пристрою десять хвилин`) }, s.knock ? "Пустити" : "Пустити з іншого пристрою") : null,
      s.marked === "absent" ? h("button", { class: "btn", type: "button", onclick: mark(null) }, "Зняти позначку «відсутній»")
        : h("button", { class: "btn", type: "button", onclick: mark("absent") }, "Позначити відсутнім"),
      s.attempt ? h("button", { class: "btn", type: "button", onclick: () => { dlg.close(); attemptDialog(s.attempt.id); } }, "Відповіді") : null,
      h("button", { class: "btn quiet", type: "button", onclick: () => dlg.close() }, "Закрити")));
}

// ---------- черга рішень ----------
const partKey = x => `${x.aid}|${x.task}|${x.part}`;
async function renderQueue(st) {
  const box = document.getElementById("c-queue");
  if (!st.counts.pending && !st.counts.offline && !live.undo) { live.queue = []; live.items = []; return box.replaceChildren(); }
  let q;
  try { q = await api("GET", `/api/t/lessons/${st.lesson.id}/queue`); } catch { return; }
  if (live.id !== st.lesson.id) return;
  live.queue = q;
  const keys = new Set(q.flatMap(i => i.tasks.flatMap(t => t.parts.map(p => `${i.attempt_id}|${t.id}|${p.i}`))));
  for (const k of [...live.hidden]) if (!keys.has(k)) live.hidden.delete(k);       // сервер рішення вже записав
  drawQueue();
}

function drawQueue() {
  const box = document.getElementById("c-queue");
  if (!box) return;
  const all = live.queue.flatMap(a => a.tasks.flatMap(t => t.parts.map(p => ({ aid: a.attempt_id, code: a.code, lo: a.lo, waiting: a.waiting, offline: a.offline_state, task: t.id, level: t.level,
    prompt: t.prompt, one: t.one_field, part: p.i, ask: p.ask, criterion: p.criterion_text, answer: p.answer })))).filter(x => !live.hidden.has(partKey(x)));
  const key = live.mode === "task" ? x => `${x.task}|${x.part}` : x => x.code;
  const groups = [];
  for (const x of all) { const k = key(x); let g = groups.find(y => y.k === k); if (!g) groups.push(g = { k, items: [] }); g.items.push(x); }
  live.items = groups.flatMap(g => g.items);
  const codes = live.queue.filter(a => a.offline_state === "pending");
  if (!all.length && !codes.length && !live.undo) return box.replaceChildren();
  const first = live.items[0];
  const row = x => h("div", { class: "queue-item" + (x === first ? " first" : "") },
    h("div", { class: "row spread" }, h("b", { class: "mono" }, x.code), h("span", { class: "note" }, levelNow(x))),
    h("p", { class: "note" }, live.mode === "task" ? x.prompt : `${x.task} · рівень ${x.level}. ${x.prompt}`),
    h("p", { class: "qa" }, !x.one && x.ask ? h("b", {}, x.ask + ": ") : null, x.answer || "(порожньо)"),
    h("div", { class: "row spread" }, live.mode === "task" ? h("span") : h("span", {}, "Ознака: " + x.criterion),
      h("div", { class: "decide" }, h("button", { class: "btn", type: "button", "data-k": "y" + partKey(x), onclick: () => decideItem(x, true) }, "✓ виконано"),
        h("button", { class: "btn", type: "button", "data-k": "n" + partKey(x), onclick: () => decideItem(x, false) }, "✗ ні"))));
  rebuild(box, h("section", { class: "sheet stack" },
    h("div", { class: "row spread" }, h("h2", {}, all.length ? `Чекають вашого рішення: ${nPl(all.length, "відповідь", "відповіді", "відповідей")}` : "Черга рішень"),
      h("div", { class: "row" }, live.undo ? h("button", { class: "btn small", type: "button", onclick: undoDecision }, `↶ Скасувати: ${live.undo.code} ${live.undo.ok ? "✓" : "✗"}`) : null,
        h("button", { class: "btn quiet small", type: "button", onclick: () => { live.mode = live.mode === "task" ? "student" : "task"; drawQueue(); } }, live.mode === "task" ? "Показати за учнями" : "Показати за завданнями"))),
    all.length ? h("p", { class: "note" }, "Клавіші для першої відповіді: ", h("span", { class: "kbd" }, "1"), " виконано, ", h("span", { class: "kbd" }, "0"), " ні, ", h("span", { class: "kbd" }, "A"), " усе виконано в цього учня, ", h("span", { class: "kbd" }, "Z"), " скасувати останнє.") : null,
    codes.map(a => h("div", { class: "queue-item" }, h("div", { class: "row spread" }, h("b", { class: "mono" }, a.code), h("span", { class: "chip warn" }, "відповіді з коду в чаті"),
      h("div", { class: "row" }, h("button", { class: "btn", type: "button", onclick: () => offlineDecision(a.attempt_id, true) }, "Зарахувати код"),
        h("button", { class: "btn quiet", type: "button", onclick: () => offlineDecision(a.attempt_id, false) }, "Не зараховувати"))))),
    groups.map(g => h("div", { class: "stack queue-group" },
      live.mode === "task" ? h("h3", {}, `${g.items[0].task} · рівень ${g.items[0].level} · ${g.items[0].criterion}`)
        : h("div", { class: "row spread" }, h("h3", { class: "mono" }, g.k), h("button", { class: "btn small", type: "button", onclick: () => decideAll(g.items[0]) }, "Усе виконано")),
      g.items.map(row)))));
}
const levelNow = x => `зараз рівень ${x.lo}${x.waiting.length ? `, ${x.waiting.length === 1 ? "рівень" : "рівні"} ${x.waiting.join(", ")} ${x.waiting.length === 1 ? "чекає" : "чекають"}` : ""}`;
const offlineDecision = async (aid, accept) => { await act(() => api("POST", `/api/t/attempts/${aid}/offline`, { accept }), accept ? "Зараховано" : "Не зараховано"); refreshLesson(); };
const decide = (aid, task, part, ok) => act(() => api("POST", `/api/t/attempts/${aid}/explain`, { decisions: [ok == null ? { task, part, undo: true } : { task, part, ok }] }));
async function decideItem(x, ok) {
  live.hidden.add(partKey(x));                 // одразу прибрати з екрана: друге натискання дістанеться наступній
  live.undo = { ...x, ok };
  drawQueue();
  if (!(await decide(x.aid, x.task, x.part, ok))) { live.hidden.delete(partKey(x)); live.undo = null; drawQueue(); }
  scheduleRefresh();
}
async function decideAll(x) {
  const mine = live.items.filter(y => y.aid === x.aid);
  mine.forEach(y => live.hidden.add(partKey(y)));
  live.undo = null;
  drawQueue();
  if (!(await act(() => api("POST", `/api/t/attempts/${x.aid}/explain`, { all_ok: true }), `${x.code}: усе виконано`))) { mine.forEach(y => live.hidden.delete(partKey(y))); drawQueue(); }
  scheduleRefresh();
}
async function undoDecision() {
  const x = live.undo;
  if (!x) return;
  live.undo = null;
  if (await decide(x.aid, x.task, x.part, null)) live.hidden.delete(partKey(x));
  delete live.sigs.queue;
  refreshLesson();
}
function queueKeys(e) {
  if (e.repeat || e.metaKey || e.ctrlKey || e.altKey || document.querySelector("dialog[open]") || /INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName)) return;
  if (e.code === "KeyZ" && live.undo) { e.preventDefault(); return undoDecision(); }
  const x = live.items[0];
  if (!x) return;
  if (e.code === "Digit1" || e.code === "Numpad1") { e.preventDefault(); decideItem(x, true); }
  else if (e.code === "Digit0" || e.code === "Numpad0") { e.preventDefault(); decideItem(x, false); }
  else if (e.code === "KeyA") { e.preventDefault(); decideAll(x); }
}

// ---------- результати ----------
function levelCell(a) {
  if (a.voided) return h("span", { class: "chip" }, "скасовано");
  if (a.level != null) return h("span", { class: "row" }, lv(a.level), a.override_level != null ? h("span", { class: "chip", title: a.override_reason || "" }, "змінено") : null);
  if (a.status === "active") return h("span", { class: "note" }, a.started ? "працює" : "ще не починав");
  if (a.offline_state === "pending") return h("span", { class: "chip warn" }, "код із чату: вирішіть");
  if (a.pending) return h("span", {}, `${a.lo}`, h("span", { class: "note" }, a.waiting.length ? `, ${a.waiting.length === 1 ? "рівень" : "рівні"} ${a.waiting.join(", ")} ${a.waiting.length === 1 ? "чекає" : "чекають"}` : ", чекає рішення"));
  return h("span", { class: "note" }, "—");
}

function renderResults(st) {
  const box = document.getElementById("c-results");
  const rowsData = st.students.filter(s => s.attempt);
  if (!rowsData.length) return box.replaceChildren();
  const L = st.lesson;
  rebuild(box, h("section", { class: "sheet stack" },
    h("div", { class: "row spread" }, h("h2", {}, "Результати"), h("span", { class: "note" },
      `Перевірка тривала: медіана ${fmtDur(st.counts.median_sec)} · остаточних рівнів: ${st.counts.final} із ${st.counts.attempts}`)),
    L.condition === "usual" ? h("p", { class: "note" }, "Умова «звичайна»: учні не бачать балів за поступ; бали рахуються лише для файла заміру.") : null,
    h("div", { class: "scroll-x" }, h("table", {},
      h("thead", {}, h("tr", {}, ["Код", "Вид", "База", "Рівень", "Бал", "Час", "Джерело", ""].map(x => h("th", {}, x)))),
      h("tbody", {}, rowsData.map(s => {
        const a = s.attempt;
        return h("tr", {},
          h("td", { class: "mono" }, s.code), h("td", {}, KIND[a.kind] || a.kind),
          h("td", { title: a.base_note || "" }, String(a.base ?? "—"), h("br"), h("span", { class: "note" }, a.base_note || "")),
          h("td", {}, levelCell(a)),
          h("td", { title: a.points_note || "" }, a.points == null ? "—" : String(a.points), a.points_note ? h("br") : null, a.points_note ? h("span", { class: "note" }, a.points_note) : null),
          h("td", {}, fmtDur(a.duration)), h("td", {}, SRC[a.source] || a.source),
          h("td", {}, h("div", { class: "row" },
            h("button", { class: "btn", type: "button", "data-k": "ans-" + a.id, onclick: () => attemptDialog(a.id) }, "Відповіді"),
            h("button", { class: "btn", type: "button", "data-k": "lev-" + a.id, onclick: () => overrideDialog(s) }, "Змінити рівень"),
            (a.status === "submitted" || a.voided) && L.accepting ? h("button", { class: "btn quiet", type: "button", "data-k": "re-" + a.id, onclick: () => reopenDialog(s) }, "Дозволити доперевірку") : null)));
      }))))));
}

function reopenDialog(s) {
  const a = s.attempt;
  const dlg = dialog(h("h3", {}, `Доперевірка ${s.code}`),
    h("p", {}, a.level != null ? `Теперішній рівень (${a.level}) і бал зникнуть до нової здачі. Відповіді учня лишаться в полях; почне він сам, коли буде готовий.` : "Учень зможе почати перевірку ще раз, коли буде готовий."),
    h("div", { class: "row" }, h("button", { class: "btn primary", type: "button", onclick: async () => { await act(() => api("POST", `/api/t/attempts/${a.id}/reopen`, {}), "Учень може пройти перевірку ще раз"); dlg.close(); refreshLesson(); } }, "Дозволити"),
      h("button", { class: "btn quiet", type: "button", onclick: () => dlg.close() }, "Скасувати")));
}

async function attemptDialog(aid) {
  const d = await act(() => api("GET", `/api/t/attempts/${aid}`));
  if (!d) return;
  const mark = r => (r === 1 ? h("span", { class: "ok-mark" }, "✓") : r === 0 ? h("span", { class: "no-mark" }, "✗") : h("span", { class: "wait-mark" }, "?"));
  const choice = (t, p) => [[true, "✓ виконано"], [false, "✗ ні"]].map(([ok, text]) => h("button", { class: "btn small" + (p.r === (ok ? 1 : 0) && p.by === "teacher" ? " primary" : ""), type: "button",
    onclick: async () => { await decide(aid, t.id, p.i, ok); dlg.close(); attemptDialog(aid); refreshLesson(); } }, text));
  const dlg = dialog(
    h("div", { class: "row spread" }, h("h2", {}, `Відповіді ${d.code}`), h("button", { class: "btn quiet", type: "button", onclick: () => dlg.close() }, "Закрити")),
    h("p", { class: "note" }, `База ${d.attempt.base ?? "—"} (${d.attempt.base_note || ""}) · рівень ${d.attempt.level ?? "—"} · ${d.attempt.points_note || ""}`),
    d.tasks.length ? d.tasks.map(t => h("div", { class: "task-def stack" },
      h("p", {}, h("b", {}, `${t.id} · ${t.prev ? "з попередніх тем" : "рівень " + t.level}${t.offline ? " · код із чату чекає" : ""}. `), t.prompt),
      t.parts.map(p => h("div", { class: "row spread" },
        h("span", {}, mark(p.r), " ", p.ask ? h("b", {}, p.ask + ": ") : null, p.answer || h("span", { class: "note" }, "(порожньо)")),
        h("span", { class: "row note" }, p.expected != null ? `правильно: ${p.expected}` : "вирішує вчитель", p.by === "teacher" ? " · ваше рішення" : "",
          p.expected == null && !t.prev ? choice(t, p) : null))))) :
      h("p", { class: "muted" }, "Результат внесено вручну — завдань у цій спробі немає."));
}

function overrideDialog(s) {
  const a = s.attempt;
  const sel = h("select", {}, h("option", { value: "" }, "— як вирахувано —"), [0, 1, 2, 3].map(x => h("option", { value: String(x), selected: a.override_level === x }, `${x} — ${LEVEL_NAME[x]}`)));
  const reason = h("input", { type: "text", value: a.override_reason || "", placeholder: "напр. пояснив усно після уроку" });
  const err = h("p", { class: "alert bad", hidden: true });
  const dlg = dialog(h("form", { class: "stack", onsubmit: async ev => {
    ev.preventDefault();
    try { await api("PATCH", `/api/t/attempts/${a.id}`, { level: sel.value === "" ? null : +sel.value, reason: reason.value }); dlg.close(); toast("Рівень змінено, зміну записано в журнал"); refreshLesson(); }
    catch (e) { err.textContent = e.message; err.hidden = false; }
  } }, h("h3", {}, `Рівень ${s.code}`), h("p", { class: "note" }, `Вирахувано: ${a.lo ?? "—"}. Зміна записується в журнал.`),
    h("label", { class: "field" }, "Рівень", sel), h("label", { class: "field" }, "Причина", reason), err,
    h("div", { class: "row" }, h("button", { class: "btn primary", type: "submit" }, "Зберегти"), h("button", { class: "btn quiet", type: "button", onclick: () => dlg.close() }, "Скасувати"))));
}

// ---------- коди з чату й ручне внесення (сталі поля, щоб текст не зникав під час оновлень) ----------
const CODE_RE = /R1\.[0-9A-Z]{1,8}\.[0-9A-Z]{1,12}\.[0-9A-Z]{1,11}\.[A-Z2-7]*\.[A-Z2-7]{13}/g;
function toolsSection(id) {
  const chat = h("textarea", { placeholder: "Вставте сюди весь текст чату Zoom. На сервер підуть лише знайдені коди відповідей — без імен." });
  const found = h("p", { class: "note" });
  const out = h("div", { class: "stack" });
  chat.addEventListener("input", () => { found.textContent = `Знайдено кодів: ${(chat.value.match(CODE_RE) || []).length}`; });
  const manual = h("textarea", { placeholder: "Кожен рядок: код і рівень, напр.\nА07 2\nА11 0" });
  const mout = h("div", { class: "stack" });
  return h("section", { class: "sheet stack" }, h("h2", {}, "Коли не все пройшло з пристроїв"),
    h("div", { class: "grid2" },
      h("details", {}, h("summary", {}, "Вставити коди з чату"), h("div", { class: "stack" }, chat, found,
        h("button", { class: "btn", type: "button", onclick: async () => {
          const codes = [...new Set(chat.value.match(CODE_RE) || [])];
          if (!codes.length) return toast("Кодів не знайдено");
          const r = await act(() => api("POST", `/api/t/lessons/${id}/codes`, { codes }));
          if (r) { refreshLesson(); out.replaceChildren(h("ul", { class: "plain" }, r.results.map(x => h("li", {}, `${x.student || x.code}: ${x.ok ? `прийнято (${nPl(x.answers, "відповідь", "відповіді", "відповідей")}) — вирішіть у черзі, чи зараховувати` : x.message}`)))); chat.value = ""; found.textContent = ""; }
        } }, "Надіслати коди"), out)),
      h("details", {}, h("summary", {}, "Внести рівні вручну"), h("div", { class: "stack" }, manual,
        h("button", { class: "btn", type: "button", onclick: async () => {
          const lines = manual.value.split(/\n+/).map(x => x.trim()).filter(Boolean);
          const good = lines.map(x => [x, x.match(/^([A-Za-zА-Яа-яІіЇїЄє]\s?\d{1,3})\s*[:;,.=—–\-\s]\s*(\d)$/)]);
          const rows = good.filter(([, m]) => m).map(([, m]) => ({ code: m[1], level: m[2] }));
          if (!rows.length) return toast("Немає рядків «код рівень»");
          const r = await act(() => api("POST", `/api/t/lessons/${id}/manual`, { rows }));
          if (!r) return;
          mout.replaceChildren(h("ul", { class: "plain" }, r.results.map(x => h("li", {}, `${x.code}: ${x.ok ? "внесено" : x.message}`))));
          let k = 0;
          manual.value = good.filter(([, m]) => !m || !r.results[k++].ok).map(([x]) => x).join("\n");      // лишається те, що не внесено
          refreshLesson();
        } }, "Внести"), mout))));
}

async function renderExports(st) {
  const box = document.getElementById("c-exports");
  const L = st.lesson;
  let crit = [];
  if (L.phase === "after" || L.published_at) { try { crit = await api("GET", `/api/t/lessons/${L.id}/criteria`); } catch { /* */ } }
  if (live.id !== L.id) return;
  box.replaceChildren(h("section", { class: "sheet stack" }, h("h2", {}, "Після уроку"),
    crit.filter(x => x.missed).length ? h("div", { class: "stack" }, h("p", { class: "eyebrow" }, "Найчастіше не виконано"),
      h("ul", { class: "plain" }, crit.filter(x => x.missed).slice(0, 6).map(x => h("li", {}, `${x.missed} із ${x.of} · рівень ${x.level} · ${x.text}`)))) : null,
    h("div", { class: "row" },
      h("a", { class: "btn", href: `/api/t/lessons/${L.id}/export.csv` }, "Файл для заміру (CSV)"),
      h("a", { class: "btn", href: `/api/t/lessons/${L.id}/criteria.csv` }, "Код × ознака (CSV)"),
      h("a", { class: "btn quiet", href: `#/class/${st.class.id}` }, "Зведення за темою — на сторінці класу"),
      h("button", { class: "btn quiet", type: "button", title: "Перерахувати рівні й бали за поточними правилами класу; дія записується в журнал", onclick: async () => { const r = await act(() => api("POST", `/api/t/lessons/${L.id}/recalc`, {})); if (r) { toast(r.changed ? `Перераховано; змінилося: ${nPupils(r.changed)}` : "Перераховано; нічого не змінилося"); refreshLesson(); } } }, "Перерахувати")),
    h("p", { class: "note" }, `Перші десять стовпців файла — як на сторінці «Раунд»; стовпці команди й ролей поки порожні. Тема — версія ${L.topic_version}.`)));
}

// ---------- копії й стан ----------
function securitySheet() {
  const old = h("input", { type: "password", autocomplete: "current-password", required: true });
  const pw = h("input", { type: "password", autocomplete: "new-password", required: true, minlength: "10" });
  const pw2 = h("input", { type: "password", autocomplete: "new-password", required: true, minlength: "10" });
  const msg = h("p", { class: "alert", hidden: true, role: "status" });
  const say = (text, cls) => { msg.className = "alert " + cls; msg.textContent = text; msg.hidden = false; };
  return sheet(h("h2", {}, "Безпека входу"),
    h("details", {}, h("summary", {}, "Змінити пароль"), h("form", { class: "stack narrow", onsubmit: async ev => {
      ev.preventDefault();
      if (pw.value !== pw2.value) return say("Паролі не збігаються", "bad");
      try { await api("POST", "/api/t/password", { old: old.value, new: pw.value }); ev.target.reset(); say("Пароль змінено; на інших пристроях сеанси закрито.", "good"); }
      catch (e) { say(e.message, "bad"); }
    } }, h("label", { class: "field" }, "Теперішній пароль", old), h("label", { class: "field" }, "Новий пароль", h("span", { class: "hint" }, "щонайменше 10 знаків"), pw),
      h("label", { class: "field" }, "Новий пароль ще раз", pw2), h("button", { class: "btn primary", type: "submit" }, "Змінити"))),
    h("div", { class: "row" }, h("button", { class: "btn", type: "button", onclick: async () => {
      const r = await act(() => api("POST", "/api/t/logout-all", {}));
      if (r) say(r.closed ? `Закрито сеансів на інших пристроях: ${r.closed}` : "Інших відкритих сеансів немає.", "good");
    } }, "Вийти на всіх інших пристроях")), msg);
}

async function adminPage() {
  const s = await api("GET", "/api/t/admin/status");
  const out = h("div", { class: "stack" });
  const audit = h("div", {});
  app.replaceChildren(h("h1", {}, "Копії й стан"),
    h("div", { class: "grid3" },
      sheet(h("p", { class: "eyebrow" }, "Версія"), h("p", { class: "kpi" }, s.version), h("p", { class: "note" }, `база ${(s.db_bytes / 1024).toFixed(0)} КБ · вільно ${(s.free_mb / 1024).toFixed(1).replace(".", ",")} ГБ`)),
      sheet(h("p", { class: "eyebrow" }, "Остання копія"), h("p", { class: "kpi" }, s.last_backup ? `${fmtD(s.last_backup.at)} ${fmtT(s.last_backup.at)}` : "ще немає"), h("p", { class: "note" }, "щоночі й після кожного закритого уроку; дві доби — усі, далі 14 денних і 8 тижневих")),
      sheet(h("p", { class: "eyebrow" }, "У базі"), h("p", {}, `класів ${s.counts.class} · кодів ${s.counts.student} · уроків ${s.counts.lesson} · спроб ${s.counts.attempt}`))),
    sheet(h("div", { class: "row" },
      h("button", { class: "btn primary", type: "button", onclick: async () => { const r = await act(() => api("POST", "/api/t/admin/backup", {}), "Копію зроблено"); if (r) adminPage(); } }, "Зробити копію зараз"),
      h("button", { class: "btn", type: "button", onclick: async () => {
        const r = await act(() => api("POST", "/api/t/admin/backup/verify", {}));
        if (r) out.replaceChildren(h("p", { class: "alert " + (r.integrity ? "good" : "bad") }, `${r.file}: ${r.integrity ? "відкривається, цілісність гаразд" : "ПОШКОДЖЕНО"} · ${Object.entries(r.counts).map(([k, v]) => `${TABLE[k] || k} ${v}`).join(", ")}`));
      } }, "Перевірити останню копію"),
      h("button", { class: "btn quiet", type: "button", onclick: async () => {
        if (!out.querySelector(".sure")) {
          const list = await act(() => api("GET", "/api/t/admin/purge"));
          if (!list) return;
          if (!list.length) return out.replaceChildren(h("p", { class: "alert" }, "Немає класів, у яких минув строк зберігання."));
          return out.replaceChildren(h("div", { class: "alert sure stack" }, h("p", {}, h("b", {}, `Буде видалено докладні дані: ${nPl(list.length, "урок", "уроки", "уроків")}. `), "Лишаться зведення за темами. Спершу зробиться копія бази."),
            h("ul", { class: "plain" }, list.map(x => h("li", {}, `${x.class_label} · ${fmtD(x.created_at)} · ${x.title} (строк ${x.retention_until})`))), h("p", {}, "Натисніть «Очистити за строком» ще раз, щоб видалити.")));
        }
        const r = await act(() => api("POST", "/api/t/admin/purge", {}));
        if (r) out.replaceChildren(h("p", { class: "alert good" }, `Очищено уроків: ${r.lessons}`));
      } }, "Очистити за строком")), out,
      h("p", { class: "note" }, "Копії лежать на тому самому комп'ютері. З сервера їх забирає ваш Mac: deploy/mac/pull-backup.sh."),
      h("div", { class: "scroll-x" }, h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "Файл"), h("th", {}, "Коли"), h("th", {}, "Розмір"))),
        h("tbody", {}, s.backups.map(b => h("tr", {}, h("td", { class: "mono" }, b.name), h("td", {}, `${fmtD(b.at)} ${fmtT(b.at)}`), h("td", {}, `${(b.size / 1024).toFixed(0)} КБ`))))))),
    securitySheet(),
    sheet(h("details", { ontoggle: async ev => {
      if (!ev.target.open || audit.firstChild) return;
      const items = await api("GET", "/api/t/admin/audit");
      audit.replaceChildren(h("div", { class: "scroll-x" }, h("table", {}, h("tbody", {}, items.map(x => h("tr", {},
        h("td", {}, `${fmtD(x.at)} ${fmtT(x.at)}`), h("td", {}, x.actor), h("td", { class: "mono" }, x.action), h("td", { class: "note" }, x.meta_json)))))));
    } }, h("summary", {}, "Журнал дій (останні 200)"), audit)));
}

route();
