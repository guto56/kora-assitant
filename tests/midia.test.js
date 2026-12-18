// Rádio e sons para dormir da caixinha. Rode com: node tests/midia.test.js
const path = require("path");
const { Midia, SONS, gerarRuido, somarGotas, FADE_MS, DUCK } = require(path.join(__dirname, "..", "static", "device", "midia.js"));

let fail = 0;
const check = (ok, name, extra = "") => { if (!ok) fail++; console.log(ok ? "ok  " : "FAIL", name, extra); };

// gerador de números fixo (os testes não dependem da sorte)
function semente(s) { return () => { s = (s * 1103515245 + 12345) % 2147483648; return s / 2147483648; }; }

/* ---------- ruídos */
for (const tipo of ["branco", "rosa", "marrom"]) {
  const r = gerarRuido(tipo, 44100, semente(3));
  let max = 0, soma = 0, nan = false;
  for (const v of r) { if (!Number.isFinite(v)) nan = true; max = Math.max(max, Math.abs(v)); soma += v * v; }
  const rms = Math.sqrt(soma / r.length);
  check(!nan && max <= 1.5 && rms > 0.02, `ruído ${tipo} sem estouro e com som`, `max=${max.toFixed(2)} rms=${rms.toFixed(3)}`);
}
// o marrom é "grave": amostras vizinhas quase iguais; o branco não
const dif = (r) => { let d = 0; for (let i = 1; i < r.length; i++) d += Math.abs(r[i] - r[i - 1]); return d / r.length; };
const rel = (r) => dif(r) / Math.sqrt(r.reduce((a, v) => a + v * v, 0) / r.length);
check(rel(gerarRuido("marrom", 20000, semente(5))) < rel(gerarRuido("branco", 20000, semente(5))) / 5, "ruído marrom é mais grave que o branco");
{
  const g = gerarRuido("marrom", 10000, semente(9));
  const passo = dif(g);
  check(Math.abs(g[g.length - 1] - g[0]) < passo * 4, "fim emenda no começo (loop sem estalo)", `${g[g.length - 1]} vs ${g[0]} (passo ${passo})`);
  const r = gerarRuido("branco", 10000, semente(9));
  const antes = r.reduce((a, v) => a + Math.abs(v), 0);
  somarGotas(r, 8000, semente(2));
  check(r.reduce((a, v) => a + Math.abs(v), 0) !== antes, "gotas de chuva mudam o som");
}
check(Object.keys(SONS).sort().join() === ["branco", "chuva", "mar", "marrom", "rosa", "ventilador"].join(), "sons disponíveis", Object.keys(SONS).join());

/* ---------- WebAudio de mentira */
class Param { constructor(v = 0) { this.value = v; } setTargetAtTime(v) { this.value = v; } }
class Node { constructor() { this.saidas = []; } connect(n) { this.saidas.push(n); return n; } disconnect() { this.saidas = []; } }
function fakeCtx() {
  const ctx = {
    sampleRate: 8000, currentTime: 0, destination: new Node(), criados: [],
    createBuffer(ch, n, sr) { const d = new Float32Array(n); return { length: n, sampleRate: sr, getChannelData: () => d }; },
    createBufferSource() { const n = new Node(); n.start = () => { n.tocando = true; }; n.stop = () => { n.tocando = false; }; ctx.criados.push(n); return n; },
    createGain() { const n = new Node(); n.gain = new Param(1); return n; },
    createBiquadFilter() { const n = new Node(); n.frequency = new Param(); return n; },
    createOscillator() { const n = new Node(); n.frequency = new Param(); n.start = () => { n.tocando = true; }; n.stop = () => { n.tocando = false; }; ctx.criados.push(n); return n; },
  };
  return ctx;
}
// <audio> de mentira: play() resolve, ou falha para endereços com "ruim"
function fakeAudio(lista) {
  return () => {
    const a = { volume: 1, pausado: false, play() { lista.push(this.src); return this.src.includes("ruim") ? Promise.reject(new Error("NotSupported")) : Promise.resolve(); },
                pause() { this.pausado = true; }, removeAttribute() { this.src = ""; }, load() {} };
    return a;
  };
}
const espera = () => new Promise((r) => setTimeout(r, 0));

(async () => {
  let t = 1_000_000;
  const now = () => t;
  let mudou = 0;

  /* ---------- rádio */
  const tocados = [];
  let falhas = 0;
  let M = new Midia({ ctx: fakeCtx(), criarAudio: fakeAudio(tocados), now, onChange: () => mudou++ });
  M.onFalha = () => falhas++;
  check(M.estado() === null, "começa sem nada tocando");
  check(!M.aplicar({ ordem: "radio", nome: "X", urls: ["javascript:alert(1)", "file:///etc"] }), "rádio só aceita http/https");
  check(M.aplicar({ ordem: "radio", nome: "Jovem Pan", urls: ["https://ruim.exemplo/1", "https://bom.exemplo/2"] }), "toca rádio");
  await espera(); await espera();
  check(tocados.join() === "https://ruim.exemplo/1,https://bom.exemplo/2", "endereço que falha: tenta o próximo", tocados.join());
  check(M.estado() && M.estado().tipo === "radio" && M.estado().nome === "Jovem Pan" && M.el.src === "https://bom.exemplo/2", "estado diz qual rádio");
  // a rádio cai no meio e não há outro endereço: para e avisa
  M.el.onended();
  check(M.estado() === null && falhas === 1, "rádio caiu sem reserva: para e avisa");
  // a rádio toca um tempão e o sinal cai: reconecta no mesmo endereço
  M.aplicar({ ordem: "radio", nome: "CBN", urls: ["https://bom.exemplo/cbn"] });
  await espera();
  M.el.onplaying();
  t += 3 * 3600_000;
  M.el.onended();
  check(M.estado() && M.estado().nome === "CBN" && M.el.src === "https://bom.exemplo/cbn" && falhas === 1,
        "rádio que tocou horas e caiu: reconecta");
  await espera();
  M.el.onplaying(); t += 3600_000; M.el.onerror();
  check(M.estado() && M.estado().nome === "CBN", "cai de novo horas depois: reconecta de novo");
  await espera();
  M.el.onerror();                                          // caiu logo de cara: não fica em laço
  check(M.estado() === null && falhas === 2, "reconectou e não voltou a tocar: para e avisa");
  falhas = 1;
  M.aplicar({ ordem: "radio", nome: "Só ruim", urls: ["https://ruim.exemplo/a"] });
  await espera(); await espera();
  check(M.estado() === null && falhas === 2, "nenhum endereço funciona: para e avisa");

  /* ---------- volume e abaixar enquanto a Kora fala */
  M.aplicar({ ordem: "radio", nome: "Antena 1", urls: ["https://bom.exemplo/3"] });
  M.setVolume(0.6);
  check(Math.abs(M.el.volume - 0.6) < 1e-9, "volume da caixinha vale para a rádio");
  M.duck(true);
  check(Math.abs(M.el.volume - DUCK) < 1e-9, "abaixa quando a Kora ouve ou fala", M.el.volume);
  M.duck(false);
  check(Math.abs(M.el.volume - 0.6) < 1e-9, "volta depois");

  /* ---------- desligar em X minutos, com o volume caindo no fim */
  check(M.aplicar({ ordem: "desligar_em", segundos: 1800 }), "aceita desligar em 30 minutos");
  check(M.estado().ate === t + 1800_000, "guarda a hora de desligar");
  t += 1800_000 - FADE_MS / 2;
  M.tick();
  check(M.el.volume > 0.2 && M.el.volume < 0.4, "nos últimos segundos o volume vai caindo", M.el.volume);
  const el = M.el;
  t += FADE_MS;
  check(M.tick() === true && M.estado() === null && el.pausado, "desliga na hora marcada");
  check(!M.aplicar({ ordem: "desligar_em", segundos: 60 }), "desligar em… sem nada tocando não faz nada");

  /* ---------- sons para dormir */
  const ctx = fakeCtx();
  M = new Midia({ ctx, criarAudio: fakeAudio([]), now });
  check(!M.aplicar({ ordem: "som", som: "britadeira" }), "som desconhecido não toca");
  check(M.aplicar({ ordem: "som", som: "chuva", nome: "som de chuva", segundos: 3600 }), "toca som de chuva");
  const src = M.nodes.src;
  check(src.tocando && src.loop && src.buffer.length === 8000 * 6, "chuva gerada aqui, em loop de 6 s");
  check(M.estado().tipo === "som" && M.estado().ate === t + 3600_000, "som com hora para desligar");
  M.setVolume(1);
  check(Math.abs(M.nodes.gain.gain.value - SONS.chuva.nivel) < 1e-9, "nível do som respeitado", M.nodes.gain.gain.value);
  M.aplicar({ ordem: "som", som: "mar" });
  check(!src.tocando && M.nodes.lfo && M.nodes.lfo.tocando, "trocar de som para o anterior; mar tem ondas");
  check(M.estado().ate === 0, "sem tempo: toca até mandar parar");
  const buf = M.buffers.mar;
  M.aplicar({ ordem: "som", som: "mar" });
  check(M.nodes.src.buffer === buf, "não gera o mesmo som duas vezes");
  M.aplicar({ ordem: "radio", nome: "Rádio", urls: ["https://bom.exemplo/4"] });
  check(M.nodes === null && M.estado().tipo === "radio", "rádio no lugar do som");
  check(M.aplicar({ ordem: "parar" }) === true && M.estado() === null && M.el === null, "parar desliga tudo");
  check(M.aplicar({ ordem: "parar" }) === false, "parar sem nada tocando não quebra");
  check(!new Midia({ ctx: null }).aplicar({ ordem: "som", som: "chuva" }), "sem som ligado (Kora desligada) não toca");
  check(Midia.label({ tipo: "radio", nome: "Jovem Pan" }) === "Rádio Jovem Pan" && Midia.label({ tipo: "som", nome: "som de chuva" }) === "Som de chuva", "rótulos");
  check(mudou > 0, "avisa a tela quando muda");

  console.log(fail ? `\n${fail} falha(s)` : "\ntudo certo");
  process.exit(fail ? 1 : 0);
})();
