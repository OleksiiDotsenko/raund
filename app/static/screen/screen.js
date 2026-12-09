// Екран для класу: посилання, QR-код, скільки увійшло, таймер перевірки. Ні рівнів, ні балів, ні кодів учнів тут немає (Ф-81).
const app = document.getElementById("app");
const KEY = location.pathname.split("/")[2] || "";
let ST = null, offset = 0, sig = "", fails = 0;

function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k === "style") el.style.cssText = v;   // атрибут style заборонено політикою безпеки (CSP), CSSOM — ні
    else el.setAttribute(k === "className" ? "class" : k, v === true ? "" : String(v));
  }
  for (const kid of kids.flat()) if (kid != null && kid !== false) el.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  return el;
}
const mark = () => h("span", { class: "mark", "aria-hidden": "true" }, h("i"), h("i"), h("i"));
const head = () => h("header", { class: "band" }, h("span", { class: "wordmark" }, mark(), "РАУНД"),
  h("div", { class: "head" }, h("h1", {}, ST.title), h("span", { class: "cls" }, ST.class_label)));
const plural = (n, one, few, many) => {
  const a = n % 10, b = n % 100;
  return a === 1 && b !== 11 ? one : a >= 2 && a <= 4 && (b < 12 || b > 14) ? few : many;
};
// Скільки здали: смуга з часткою, без кодів і без імен.
const bar = (n, of) => h("div", { class: "meter", role: "img", "aria-label": `Здали ${n} із ${of}` },
  h("div", { class: "meter-fill", style: `width:${of ? Math.round(100 * Math.min(n, of) / of) : 0}%` }));
function published() {
  const P = ST.progress;
  if (!P) return one("Результати — на ваших сторінках", "Кожен бачить лише свій.");
  return h("div", { class: "one" }, h("p", { class: "lab" }, "Поступ класу разом"),
    h("p", { class: "steps" }, `+${P.steps}`),
    h("p", { class: "lab" }, `${plural(P.steps, "сходинка", "сходинки", "сходинок")} · піднялися ${P.rose} із ${P.decided}`),
    h("p", {}, "Свій результат кожен бачить лише на своїй сторінці."));
}
const one = (title, text) => h("div", { class: "one" }, h("h2", {}, title), text ? h("p", {}, text) : null);

function view() {
  if (ST.status === "draft") return "draft";
  if (!ST.accepting) return "closed";
  if (ST.phase === "check") return "check";
  if (ST.phase === "after") return ST.published ? "published" : "after";
  return "join";
}

function render() {
  const v = view();
  const now = JSON.stringify([v, ST.title, ST.class_label, ST.joined, ST.students, ST.link, ST.submitted, ST.progress, fails > 2]);
  if (now !== sig) {
    sig = now;
    const body = {
      draft: () => one("Урок ще не відкрито"),
      closed: () => one("Урок закрито", "Дякуємо!"),
      after: () => one("Перевірку закрито", "Свій результат побачите на своїй сторінці."),
      published,
      check: () => h("div", { class: "one" }, h("h2", {}, "Особиста перевірка"), h("div", { class: "timer", id: "timer" }),
        h("div", { class: "done-row" }, bar(ST.submitted || 0, ST.joined || 0), h("span", { class: "count" }, `Здали ${ST.submitted || 0} із ${ST.joined}`))),
      join: () => h("div", { class: "mid" }, h("img", { src: `/api/e/${KEY}/qr.svg`, alt: "QR-код посилання на урок" }),
        h("div", { class: "big" }, h("span", { class: "lab" }, "Відкрийте посилання"), h("span", { class: "url" }, ST.link.replace(/^https?:\/\//, "")),
          h("span", { class: "lab" }, "або код уроку"), h("span", { class: "code" }, ST.join_code),
          h("span", { class: "count" }, `Увійшло ${ST.joined} із ${ST.students}`), bar(ST.joined, ST.students))),
    }[v]();
    app.replaceChildren(head(), body, fails > 2 ? h("p", { class: "off" }, "Немає зв'язку із сервером — відновлюю") : h("span"));
  }
  tick();
}

function tick() {
  const el = document.getElementById("timer");
  if (!el || !ST || !ST.check_ends_at) return;
  const left = Math.max(0, Math.round(ST.check_ends_at - (Date.now() / 1000 + offset)));
  el.textContent = `${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}`;
  el.classList.toggle("low", left <= 60);
}

async function load() {
  try {
    const r = await fetch(`/api/e/${KEY}/state`, { cache: "no-store" });
    if (r.status === 404) { app.replaceChildren(h("div", { class: "one" }, h("h2", {}, "Такого екрана немає"))); return; }
    if (!r.ok) throw new Error();
    ST = await r.json();
    offset = ST.server_time - Date.now() / 1000;
    fails = 0;
  } catch { fails++; }
  if (ST) render();
  setTimeout(load, 2500);
}
setInterval(tick, 500);
load();
