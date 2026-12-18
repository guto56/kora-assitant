// Testes do alto-falante da caixinha (static/device/audio.js) com um navegador de mentira.
// Rode com: node tests/audio.test.js
const fs = require("fs");
const path = require("path");
const vm = require("vm");

let fail = 0;
const check = (ok, name, extra = "") => { if (!ok) fail++; console.log(ok ? "ok  " : "FAIL", name, extra); };

// ---- navegador de mentira: só o que o Speaker usa
const vivos = new Set();
let n = 0;
const listeners = (o) => {
  o._ev = {};
  o.addEventListener = (t, f) => { (o._ev[t] = o._ev[t] || []).push(f); };
  o.fire = (t) => (o._ev[t] || []).forEach((f) => f());
  return o;
};
class MediaSource {
  constructor() { listeners(this); this.readyState = "open"; }
  static isTypeSupported() { return true; }
  addSourceBuffer() { return listeners({ updating: false, appendBuffer() {}, mode: "" }); }
  endOfStream() {}
}
const el = listeners({ src: "", volume: 1, play: () => Promise.resolve(), pause() {}, load() {},
                       removeAttribute(a) { if (a === "src") this.src = ""; } });
const ctx = { currentTime: 0, destination: {}, createGain: () => ({ gain: { value: 1, setTargetAtTime() {} }, connect() {} }) };
const win = {
  MediaSource,
  URL: { createObjectURL: () => { const u = "blob:" + ++n; vivos.add(u); return u; }, revokeObjectURL: (u) => vivos.delete(u) },
  Blob: class { constructor(parts) { this.parts = parts; } },
  setTimeout, clearTimeout,
};
win.window = win;
const src = fs.readFileSync(path.join(__dirname, "..", "static", "device", "audio.js"), "utf8");
vm.runInNewContext(src, win);
const { Speaker } = win.KoraAudio;

const sp = new Speaker(ctx, el);
for (let i = 0; i < 50; i++) {      // 50 respostas em MP3 (edge-tts), algumas interrompidas no meio
  sp.begin();
  sp.pushMp3(new Uint8Array([1, 2, 3]));
  if (i % 3) win.MediaSource && sp.mp3 && sp.mp3.ms.fire("sourceopen");
  sp.pushMp3(new Uint8Array([4, 5]));
  if (i % 5) sp.end();
}
check(vivos.size <= 1, "50 respostas em MP3 não deixam o áudio delas preso na memória", `(${vivos.size} endereços vivos de ${n})`);
sp.stop();
check(vivos.size === 0, "parar solta o último");

// sem MediaSource: toca o arquivo inteiro no fim; o anterior é solto quando vem outro
win.MediaSource = undefined;
const sp2 = new Speaker(ctx, el);
for (let i = 0; i < 10; i++) { sp2.begin(); sp2.pushMp3(new Uint8Array([1])); sp2.end(); }
check(vivos.size <= 1, "sem MediaSource também solta", `(${vivos.size})`);
check(el.src && vivos.has(el.src), "a resposta que está tocando continua com o endereço válido");

console.log(fail ? `${fail} falharam` : "todos passaram");
process.exit(fail ? 1 : 0);
