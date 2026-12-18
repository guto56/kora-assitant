// Confere que o modelo "Kora" no navegador (static/device/wakeword.js) dá as mesmas notas
// que o Python do treino. Rode com: node tests/wakeword.test.js
// Precisa de onnxruntime-node (npm install onnxruntime-node); sem ele, só pula.
// As notas de referência saem de: python wakeword/kora_ww.py notas --wavs tests/fixtures/*.wav
const fs = require("fs");
const path = require("path");
const W = require(path.join(__dirname, "..", "static", "device", "wakeword.js"));

let fail = 0;
const check = (ok, name, extra = "") => { if (!ok) fail++; console.log(ok ? "ok  " : "FAIL", name, extra); };

function readWav(file) {
  const b = fs.readFileSync(file);
  let off = 12, data = null, sr = 0;
  while (off + 8 <= b.length) {
    const id = b.toString("ascii", off, off + 4), size = b.readUInt32LE(off + 4);
    if (id === "fmt ") sr = b.readUInt32LE(off + 12);
    if (id === "data") { data = b.subarray(off + 8, off + 8 + size); break; }
    off += 8 + size + (size & 1);
  }
  if (sr !== 16000) throw new Error(`${file}: precisa ser 16 kHz`);
  const pcm = new Float32Array(data.length / 2);
  for (let i = 0; i < pcm.length; i++) pcm[i] = data.readInt16LE(i * 2) / 32768;
  return pcm;
}

(async () => {
  // regra de disparo (não precisa de modelo)
  const fake = Object.create(W.WakeModel.prototype);
  fake.run = 0;
  const lv = W.SENSITIVITY.media;
  const hits = [lv.threshold + 0.01, lv.threshold + 0.01, lv.threshold + 0.01].map((s) => fake.check(s, "media"));
  check(hits.indexOf(true) === lv.consecutive - 1, "dispara depois de N pedaços seguidos acima do limiar", JSON.stringify(hits));
  fake.run = 0;
  check(!fake.check(lv.threshold + 0.1, "media", 0.2), "limiar mais alto enquanto a Kora fala");

  let ort = null;
  for (const m of ["onnxruntime-node"]) { try { ort = require(m); break; } catch {} }
  const ref = path.join(__dirname, "fixtures", "kora-notas.json");
  const models = path.join(__dirname, "..", "static", "device", "models") + path.sep;
  if (!ort || !fs.existsSync(ref) || !fs.existsSync(models + "kora.onnx")) {
    console.log("pula a comparação com o Python (precisa de onnxruntime-node, kora.onnx e tests/fixtures/kora-notas.json)");
  } else {
    const want = JSON.parse(fs.readFileSync(ref, "utf8"));
    const wm = await W.WakeModel.create(ort, models);
    for (const [file, r] of Object.entries(want)) {
      wm.reset();
      const pcm = readWav(path.join(__dirname, "fixtures", file));
      // 1 s de silêncio antes e 0,5 s depois, igual ao Python (kora_ww.py notas)
      const all = new Float32Array(16000 + pcm.length + 8000);
      all.set(pcm, 16000);
      const got = [];
      // pedaços de 512 amostras, como o microfone entrega
      for (let i = 0; i + 512 <= all.length; i += 512) got.push(...(await wm.push(all.subarray(i, i + 512))));
      const js = got.slice(r.primeiro_pedaco - 1, r.primeiro_pedaco - 1 + r.notas.length);
      const n = Math.min(js.length, r.notas.length);
      let maxDiff = 0;
      for (let i = 0; i < n; i++) maxDiff = Math.max(maxDiff, Math.abs(js[i] - r.notas[i]));
      check(n >= r.notas.length - 1 && maxDiff < 1e-3, `${file}: mesmas notas do Python`, `(${n} notas, maior diferença ${maxDiff.toExponential(2)}, maior nota ${Math.max(...js).toFixed(3)})`);
    }
    // economia no silêncio: depois de segundos de sala quieta (com e sem ruído de fundo), o "Kora"
    // tem que dar as mesmas notas de quando tudo é calculado, e o silêncio tem que poupar embeddings
    for (const file of ["so-kora.wav", "fala-kora.wav"]) {
      for (const ruido of [0, 0.002, 0.0035]) {
        const pcm = readWav(path.join(__dirname, "fixtures", file));
        const pre = 5 * 16000;
        const all = new Float32Array(pre + pcm.length + 16000);
        let seed = 7;
        const rnd = () => ((seed = (seed * 1103515245 + 12345) & 0x7fffffff) / 0x7fffffff) - 0.5;
        for (let i = 0; i < all.length; i++) all[i] = rnd() * ruido * Math.sqrt(12);   // ruído com esse RMS
        for (let i = 0; i < pcm.length; i++) all[pre + i] += pcm[i];
        const run = async (gate) => {
          wm.reset(); wm.gate = gate;
          const out = [];
          for (let i = 0; i + 512 <= all.length; i += 512) {
            for (const s of await wm.push(all.subarray(i, i + 512))) out.push({ s, quiet: wm.quiet });
          }
          return { out, saved: wm.saved };
        };
        const full = await run(false), eco = await run(true);
        let maxDiff = 0;
        for (let i = 0; i < full.out.length; i++) {
          if (eco.out[i].quiet < 12) maxDiff = Math.max(maxDiff, Math.abs(full.out[i].s - eco.out[i].s));
        }
        const peak = (r) => Math.max(...r.out.map((o) => o.s));
        check(maxDiff === 0 && peak(full) === peak(eco) && eco.saved > 20,
              `${file} depois de 5 s quietos (ruído ${ruido}): mesmas notas com a economia no silêncio`,
              `(maior diferença ${maxDiff}, nota máxima ${peak(eco).toFixed(3)}, ${eco.saved} embeddings poupados)`);
      }
    }
    wm.gate = true;

    // modelo aprendido com o uso: se o endereço falhar, usa o kora.onnx da pasta; a troca a quente funciona
    const fb = await W.WakeModel.create(ort, models, {}, models + "nao-existe.onnx");
    check(!!fb.sCls, "endereço do modelo aprendido falhou: usa o kora.onnx original");
    const before = wm.sCls;
    await wm.swapClassifier(models + "kora.onnx");
    check(wm.sCls && wm.sCls !== before, "troca o kora.onnx sem recriar o resto");
    let swapErr = null;
    try { await wm.swapClassifier(models + "nao-existe.onnx"); } catch (e) { swapErr = e; }
    check(swapErr && wm.sCls, "modelo novo que não carrega: continua com o atual");
  }
  console.log(fail ? `${fail} falharam` : "todos passaram");
  process.exit(fail ? 1 : 0);
})();
