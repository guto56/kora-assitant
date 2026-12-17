/* VAD da caixinha: decide quando a pessoa começou e terminou de falar.
 *
 * No aparelho físico isso roda no chip (ESP-SR VADNet ou Silero). Aqui roda o
 * mesmo Silero VAD (v6, 16 kHz, MIT) em ONNX dentro do navegador, quadro a
 * quadro de 32 ms. Se o modelo não carregar, cai num VAD de energia simples.
 *
 * Funciona no navegador (window.KoraVAD) e no Node (require) para os testes.
 */
(function (root) {
  "use strict";

  const SR = 16000;
  const FRAME = 512;      // 32 ms a 16 kHz: o tamanho que o Silero espera
  const CONTEXT = 64;     // o Silero v5/v6 precisa das 64 amostras anteriores coladas na frente
  const FRAME_MS = (FRAME / SR) * 1000;

  class SileroVAD {
    /* ort: onnxruntime (web ou node). model: URL (navegador) ou bytes (Node). */
    static async create(ort, model, options = {}) {
      const session = await ort.InferenceSession.create(model, options);
      return new SileroVAD(ort, session);
    }
    constructor(ort, session) {
      this.ort = ort;
      this.session = session;
      this.name = "Silero VAD v6";
      this.sr = new ort.Tensor("int64", BigInt64Array.from([BigInt(SR)]), []);
      this.reset();
    }
    reset() {
      this.state = new this.ort.Tensor("float32", new Float32Array(2 * 128), [2, 1, 128]);
      this.context = new Float32Array(CONTEXT);
    }
    /* frame: Float32Array(512) em -1..1 a 16 kHz. Devolve a probabilidade de fala 0..1. */
    async prob(frame) {
      const x = new Float32Array(CONTEXT + FRAME);
      x.set(this.context, 0);
      x.set(frame, CONTEXT);
      this.context = frame.slice(FRAME - CONTEXT);
      const out = await this.session.run({
        input: new this.ort.Tensor("float32", x, [1, CONTEXT + FRAME]),
        state: this.state,
        sr: this.sr,
      });
      this.state = out.stateN;
      return out.output.data[0];
    }
  }

  /* Reserva: energia acima do ruído de fundo (aprende o ruído sozinho). */
  class EnergyVAD {
    constructor() { this.name = "energia (reserva)"; this.reset(); }
    reset() { this.floor = 0.003; }
    async prob(frame) {
      let sum = 0;
      for (let i = 0; i < frame.length; i++) sum += frame[i] * frame[i];
      const rms = Math.sqrt(sum / frame.length) + 1e-7;
      // o piso desce rápido e sobe devagar: acompanha ventilador/TV sem "aprender" a voz
      this.floor = rms < this.floor ? this.floor * 0.9 + rms * 0.1 : this.floor * 0.999 + rms * 0.001;
      this.floor = Math.max(this.floor, 0.0005);
      const snr = 20 * Math.log10(rms / this.floor);
      return Math.max(0, Math.min(1, (snr - 6) / 12));
    }
  }

  /* Transforma probabilidades por quadro em eventos "start"/"end" com histerese,
     do mesmo jeito que o firmware faria. Índices são números de quadro. */
  class Segmenter {
    constructor(opts = {}) {
      this.configure(opts);
      this.reset();
    }
    configure({ positive = 0.5, negative = 0.35, minSpeechMs = 96, endSilenceMs = 700, padMs = 320 } = {}) {
      this.positive = positive;
      this.negative = negative;
      this.minSpeech = Math.max(1, Math.round(minSpeechMs / FRAME_MS));
      this.redemption = Math.max(1, Math.round(endSilenceMs / FRAME_MS));
      this.pad = Math.round(padMs / FRAME_MS);
    }
    reset() { this.active = false; this.run = 0; this.runStart = 0; this.silence = 0; this.start = 0; }
    push(p, index) {
      if (!this.active) {
        if (p >= this.positive) {
          if (this.run === 0) this.runStart = index;
          this.run++;
          if (this.run >= this.minSpeech) {
            this.active = true;
            this.silence = 0;
            this.start = Math.max(0, this.runStart - this.pad);
            return { type: "start", start: this.start, index };
          }
        } else if (p < this.negative) {
          this.run = 0;
        }
        return null;
      }
      if (p >= this.positive) this.silence = 0;
      else if (p < this.negative) this.silence++;
      if (this.silence >= this.redemption) {
        const end = index - this.silence + 1;   // primeiro quadro de silêncio
        this.active = false;
        this.run = 0;
        this.silence = 0;
        return { type: "end", start: this.start, end, ms: Math.round((end - this.start) * FRAME_MS) };
      }
      return null;
    }
  }

  const api = { SileroVAD, EnergyVAD, Segmenter, SR, FRAME, FRAME_MS };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.KoraVAD = api;
})(typeof window !== "undefined" ? window : globalThis);
