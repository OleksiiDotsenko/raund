// Код відповідей (ТЗ, частина 2, 5.4): лише відповіді, яких сервер ще не підтвердив. Формат мусить збігатися з raund/answer_code.py.
import { hmacSha256, utf8, fromHex } from "/static/common/sha256.js";

const B36 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ";
const B32 = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
const LONG_TEXT = 40;

const esc = s => s.replace(/\\/g, "\\\\").replace(/\|/g, "\\|").replace(/~/g, "\\~");
// Довжина — у символах Python (кодові точки), а не в одиницях UTF-16.
const short = s => ([...s].length > LONG_TEXT ? "" : esc(s));

function b32(bytes) {
  let out = "", bits = 0, val = 0;
  for (const b of bytes) {
    val = (val << 8) | b; bits += 8;
    while (bits >= 5) { out += B32[(val >>> (bits - 5)) & 31]; bits -= 5; }
  }
  if (bits > 0) out += B32[(val << (5 - bits)) & 31];
  return out;
}

export function serialize(tasks, answers) {
  return tasks.map(t => {
    const a = answers[t.id];
    if (a == null) return "";
    switch (t.type) {
      case "single": return B36[a];
      case "multi": return a.slice().sort((x, y) => x - y).map(x => B36[x]).join("");
      case "match": case "order": return a.map(x => (x == null ? "_" : B36[x])).join("");
      case "input": return short(a);
      default: return (t.parts || []).map((p, i) => (p.kind === "explain" || i >= a.length ? "" : short(a[i] || ""))).join("~");
    }
  }).join("|");
}

const MAX = 500;

// gen — мить складання за годинником пристрою. Якщо код задовгий, найдовші тексти лишаються учневі для усної відповіді.
export function answerCode(lessonId, codeLat, tasks, answers, macKey, gen) {
  const left = { ...answers };
  for (;;) {
    const payload = b32(utf8(serialize(tasks, left)));
    const body = `R1.${Number(lessonId).toString(36).toUpperCase()}.${codeLat}.${Math.floor(gen).toString(36).toUpperCase()}.${payload}`;
    const code = `${body}.${b32(hmacSha256(fromHex(macKey), utf8(body)).slice(0, 8))}`;
    if (code.length <= MAX) return code;
    let worst = null;
    for (const t of tasks) {
      const a = left[t.id];
      const texts = typeof a === "string" ? [a] : Array.isArray(a) ? a.map(x => (typeof x === "string" ? x : "")) : [];
      texts.forEach((x, i) => { if (short(x).length > (worst ? worst.n : 0)) worst = { id: t.id, i, n: short(x).length }; });
    }
    if (!worst) return code;
    if (typeof left[worst.id] === "string") left[worst.id] = ""; else { left[worst.id] = left[worst.id].slice(); left[worst.id][worst.i] = ""; }
  }
}
