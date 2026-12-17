// Testes do VAD da caixinha. Rode com: node tests/vad.test.js
// A parte do Silero só roda se onnxruntime-node ou onnxruntime-web estiver instalado
// (npm install onnxruntime-node); o resto não precisa de nada.
const fs = require("fs");
const path = require("path");
const V = require(path.join(__dirname, "..", "static", "device", "vad.js"));

let fail = 0;
const check = (ok, name, extra = "") => { if (!ok) fail++; console.log(ok ? "ok  " : "FAIL", name, extra); };

// ---------- Segmenter (histerese, início e fim da fala)
function run(probs, opts) {
  const seg = new V.Segmenter(opts);
  return probs.map((p, i) => seg.push(p, i)).filter(Boolean);
}
const frames = (ms) => Math.round(ms / V.FRAME_MS);
const speech = (n) => Array(n).fill(0.9);
const quiet = (n) => Array(n).fill(0.05);

let ev = run([...quiet(20), ...speech(30), ...quiet(40)], { endSilenceMs: 700 });
check(ev.length === 2 && ev[0].type === "start" && ev[1].type === "end", "fala simples vira start + end", JSON.stringify(ev));
check(ev[0].start === 20 - frames(320), "start inclui ~320 ms antes da fala");
check(ev[1].end === 50, "end marca o primeiro quadro de silêncio");

ev = run([...quiet(10), 0.9, 0.9, ...quiet(30)], {});
check(ev.length === 0, "estalo de 64 ms não conta como fala");

ev = run([...quiet(5), ...speech(20), ...quiet(frames(400)), ...speech(20), ...quiet(40)], { endSilenceMs: 700 });
check(ev.length === 2, "pausa de 400 ms no meio não corta a frase");

ev = run([...quiet(5), ...speech(20), ...Array(60).fill(0.42), ...quiet(40)], { endSilenceMs: 700 });
check(ev.length === 2 && ev[1].end > 80, "zona entre os limiares não conta como silêncio");

// ---------- Energia (reserva)
(async () => {
  const e = new V.EnergyVAD();
  const noise = () => Float32Array.from({ length: V.FRAME }, () => (Math.random() - 0.5) * 0.004);
  const tone = () => Float32Array.from({ length: V.FRAME }, (_, i) => 0.3 * Math.sin(i / 3));
  for (let i = 0; i < 40; i++) await e.prob(noise());
  const pn = await e.prob(noise()), pt = await e.prob(tone());
  check(pn < 0.3 && pt > 0.8, "VAD de energia separa ruído de som alto", `${pn.toFixed(2)} ${pt.toFixed(2)}`);

  // ---------- Silero de verdade, com fala sintética
  let ort = null;
  for (const m of ["onnxruntime-node", "onnxruntime-web"]) { try { ort = require(m); break; } catch {} }
  if (!ort) {
    console.log("pula Silero (instale onnxruntime-node para testar o modelo)");
  } else {
    const model = path.join(__dirname, "..", "static", "device", "models", "silero_vad.onnx");
    const vad = await V.SileroVAD.create(ort, fs.readFileSync(model));
    for (const [file, minMs, maxMs] of [["fala-kora.wav", 2000, 3200], ["so-kora.wav", 200, 900]]) {
      vad.reset();
      const pcm = readWav(path.join(__dirname, "fixtures", file));
      const seg = new V.Segmenter({ endSilenceMs: 700 });
      const evs = [];
      for (let i = 0, f = 0; i + V.FRAME <= pcm.length; i += V.FRAME, f++) {
        const e2 = seg.push(await vad.prob(pcm.subarray(i, i + V.FRAME)), f);
        if (e2) evs.push(e2);
      }
      const end = evs.find((x) => x.type === "end");
      check(evs.length === 2 && end && end.ms >= minMs && end.ms <= maxMs,
        `Silero acha 1 trecho de fala em ${file}`, JSON.stringify(evs));
    }
  }
  console.log(fail ? `${fail} falhas` : "todos passaram");
  process.exit(fail ? 1 : 0);
})();

function readWav(file) {
  const b = fs.readFileSync(file);
  let off = 12;
  while (off < b.length) {
    const id = b.toString("ascii", off, off + 4), size = b.readUInt32LE(off + 4);
    if (id === "data") {
      const n = size / 2, out = new Float32Array(n);
      for (let i = 0; i < n; i++) out[i] = b.readInt16LE(off + 8 + i * 2) / 32768;
      return out;
    }
    off += 8 + size;
  }
  throw new Error("WAV sem dados");
}
