// Екран для класу: посилання, QR-код, скільки увійшло, таймер перевірки. Ні рівнів, ні балів, ні кодів учнів тут немає (Ф-81).
const app = document.getElementById("app");
const KEY = location.pathname.split("/")[2] || "";
let ST = null, offset = 0, sig = "", fails = 0;

function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) if (v != null && v !== false) el.setAttribute(k === "className" ? "class" : k, v === true ? "" : String(v));
  for (const kid of kids.flat()) if (kid != null && kid !== false) el.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  return el;
}
const head = () => h("div", { class: "head" }, h("h1", {}, ST.title), h("span", { class: "cls" }, ST.class_label));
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
  const now = JSON.stringify([v, ST.title, ST.class_label, ST.joined, ST.students, ST.link, fails > 2]);
  if (now !== sig) {
    sig = now;
    const body = {
      draft: () => one("Урок ще не відкрито"),
      closed: () => one("Урок закрито", "Дякуємо!"),
      after: () => one("Перевірку закрито", "Свій результат побачите на своїй сторінці."),
      published: () => one("Результати — на ваших сторінках", "Кожен бачить лише свій."),
      check: () => h("div", { class: "one" }, h("h2", {}, "Особиста перевірка"), h("div", { class: "timer", id: "timer" })),
      join: () => h("div", { class: "mid" }, h("img", { src: `/api/e/${KEY}/qr.svg`, alt: "QR-код посилання на урок" }),
        h("div", { class: "big" }, h("span", { class: "lab" }, "Відкрийте посилання"), h("span", { class: "url" }, ST.link.replace(/^https?:\/\//, "")),
          h("span", { class: "lab" }, "або код уроку"), h("span", { class: "code" }, ST.join_code),
          h("span", { class: "count" }, `Увійшло ${ST.joined} із ${ST.students}`))),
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
