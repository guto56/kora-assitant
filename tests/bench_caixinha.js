// Mede o custo do pipeline de áudio da caixinha (VAD Silero + wake word) por segundo de áudio.
// Rode com: node tests/bench_caixinha.js [web|node] [segundos]
// Precisa de onnxruntime-web (o mesmo do navegador, em WebAssembly) ou onnxruntime-node instalados
// fora do repo (NODE_PATH=.../node_modules). "web" é o mais parecido com o navegador.
const fs = require("fs");
const path = require("path");
const V = require(path.join(__dirname, "..", "static", "device", "vad.js"));
const W = require(path.join(__dirname, "..", "static", "device", "wakeword.js"));

const kind = process.argv[2] || "web";
const seconds = +(process.argv[3] || 20);
const models = path.join(__dirname, "..", "static", "device", "models") + path.sep;

function readWav(file) {
  const b = fs.readFileSync(file);
  let off = 12, data = null;
  while (off + 8 <= b.length) {
    const id = b.toString("ascii", off, off + 4), size = b.readUInt32LE(off + 4);
    if (id === "data") { data = b.subarray(off + 8, off + 8 + size); break; }
    off += 8 + size + (size & 1);
  }
  const pcm = new Float32Array(data.length / 2);
  for (let i = 0; i < pcm.length; i++) pcm[i] = data.readInt16LE(i * 2) / 32768;
  return pcm;
}

// Sala de verdade: quase sempre silêncio com um ruído de fundo leve, e de vez em quando fala.
function sala(total, falaFrac, ruido = 0.004) {
  const fala = readWav(path.join(__dirname, "fixtures", "fala-kora.wav"));
  const out = new Float32Array(total);
  let seed = 1;
  const rnd = () => ((seed = (seed * 1103515245 + 12345) & 0x7fffffff) / 0x7fffffff) - 0.5;
  for (let i = 0; i < total; i++) out[i] = rnd() * ruido;   // ruído de fundo (0.004 = sala quieta, ~ -59 dBFS)
  const nFalas = Math.round((total * falaFrac) / fala.length);
  for (let k = 0; k < nFalas; k++) {
    const at = Math.floor(((k + 0.5) / nFalas) * (total - fala.length));
    for (let i = 0; i < fala.length; i++) out[at + i] += fala[i];
  }
  return out;
}

(async () => {
  let ort;
  try {
    ort = require(kind === "node" ? "onnxruntime-node" : "onnxruntime-web");
  } catch {
    console.log(`pula: precisa de ${kind === "node" ? "onnxruntime-node" : "onnxruntime-web"} (npm install fora do repo + NODE_PATH)`);
    return;
  }
  if (kind !== "node") {
    ort.env.wasm.numThreads = 1;
    ort.env.logLevel = "error";
  }
  const opt = kind === "node" ? {} : { executionProviders: ["wasm"] };
  const load = (f) => (kind === "node" ? f : fs.readFileSync(f));
  const vad = await V.SileroVAD.create(ort, load(models + "silero_vad.onnx"), opt);
  const mk = (n) => ort.InferenceSession.create(load(models + n), opt);
  const [mel, emb, cls] = await Promise.all([mk("melspectrogram.onnx"), mk("embedding_model.onnx"), mk("kora.onnx")]);
  const wm = new W.WakeModel(ort, mel, emb, cls);

  const cenarios = [[0, 0.004, "sala quieta"], [0.15, 0.004, "sala quieta, 15% fala"], [0.15, 0.03, "ventilador/TV, 15% fala"]];
  for (const gate of [false, true]) for (const [falaFrac, ruido, nome] of cenarios) {
    const audio = sala(seconds * 16000, falaFrac, ruido);
    wm.gate = gate;
    vad.reset(); wm.reset();
    // aquece
    for (let i = 0; i < 5 * 16000; i += 512) { await vad.prob(audio.subarray(i, i + 512)); await wm.push(audio.subarray(i, i + 512)); }
    vad.reset(); wm.reset();
    if (global.gc) global.gc();
    const mem0 = process.memoryUsage();
    let tVad = 0, tWake = 0, maxFrame = 0, speechFrames = 0;
    const cpu0 = process.cpuUsage();
    for (let i = 0; i + 512 <= audio.length; i += 512) {
      const fr = audio.subarray(i, i + 512);
      const a = performance.now();
      const p = await vad.prob(fr);
      const b = performance.now();
      if (p >= 0.5) speechFrames++;
      await wm.push(fr);
      const c = performance.now();
      tVad += b - a; tWake += c - b; maxFrame = Math.max(maxFrame, c - a);
    }
    const cpu = process.cpuUsage(cpu0);
    const mem1 = process.memoryUsage();
    const per = (t) => (t / seconds).toFixed(1);
    console.log(JSON.stringify({
      ort: kind, cenario: nome, economia_no_silencio: gate, embeddings_poupados: wm.saved,
      ms_por_s_audio: { vad: +per(tVad), wake: +per(tWake), total: +per(tVad + tWake) },
      cpu_ms_por_s_audio: +(((cpu.user + cpu.system) / 1000) / seconds).toFixed(1),
      pior_quadro_ms: +maxFrame.toFixed(2),
      quadros_fala: speechFrames,
      heap_mb_delta: +((mem1.heapUsed - mem0.heapUsed) / 1048576).toFixed(1),
      rss_mb: +(mem1.rss / 1048576).toFixed(0),
    }));
  }
})();
