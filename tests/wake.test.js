// Testes da palavra de ativação. Rode com: node tests/wake.test.js
const W = require(process.argv[2] || require("path").join(__dirname, "..", "static", "wake.js"));
const cases = [
  // [texto, sensibilidade, esperado wake, cmd esperado]
  ["Kora acende a luz", "media", true, "acende a luz"],
  ["Cora, que horas são", "media", true, "que horas são"],
  ["Korra", "media", true, ""],
  ["Quora toca música", "media", true, "toca música"],
  ["ei Kora apaga a luz", "media", true, "apaga a luz"],
  ["ok Korah", "media", true, ""],
  ["Gora liga a tv", "media", true, "liga a tv"],
  ["cara que calor", "media", false, ""],
  ["que horas são", "media", false, ""],
  ["agora não", "media", false, ""],
  ["o cara falou Kora", "media", false, ""],
  ["acende a luz Kora", "media", false, ""],
  ["cola aqui", "media", false, ""],
  ["cara acende a luz", "alta", false, ""],
  ["Gora liga a tv", "baixa", false, ""],
  ["Kora liga a tv", "baixa", true, "liga a tv"],
  ["corpo", "alta", false, ""],
  ["Kola", "baixa", false, ""],
];
let fail = 0;
for (const [t, s, wake, cmd] of cases) {
  const r = W.detect(t, { sensitivity: s });
  const ok = r.wake === wake && (!wake || r.cmd === cmd);
  if (!ok) fail++;
  console.log(ok ? "ok  " : "FAIL", JSON.stringify(t).padEnd(26), s.padEnd(6), JSON.stringify(r));
}
// segunda chance: "Kola" na baixa é quase; com secondChance acorda
const near = W.detect("Kola", { sensitivity: "baixa" });
const retry = W.detect("Kola liga a luz", { sensitivity: "baixa", secondChance: true });
console.log(near.near && retry.wake ? "ok  " : "FAIL", "segunda chance", JSON.stringify(near), JSON.stringify(retry));
if (!(near.near && retry.wake)) fail++;
console.log(W.mentionsWake("Oi, eu sou a Kora.") && !W.mentionsWake("Agora são 18:25.") ? "ok   eco" : (fail++, "FAIL eco"));
console.log(fail ? `${fail} falhas` : "todos passaram");
process.exit(fail ? 1 : 0);
