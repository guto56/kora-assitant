/* Wake word "Kora" da caixinha: modelo treinado (openWakeWord), rodando no navegador.
 *
 * É o mesmo cálculo do treino (wakeword/kora_ww.py), passo a passo:
 *   a cada 80 ms (1280 amostras a 16 kHz, mais 480 de contexto)
 *     -> melspectrogram.onnx: 8 quadros de 32 bandas   (mel / 10 + 2, como o openWakeWord)
 *     -> embedding_model.onnx com os últimos 76 quadros: 96 números
 *     -> kora.onnx com os últimos 16 embeddings (~2 s): chance de ter sido "Kora", 0..1
 * Nada disso precisa de internet nem do reconhecimento do Chrome. No aparelho, a mesma
 * ideia roda no chip (com um modelo menor, tipo microWakeWord, treinado com os mesmos dados).
 *
 * Funciona no navegador (window.KoraWakeModel) e no Node (require) para os testes.
 */
(function (root) {
  "use strict";

  const SR = 16000;
  const CHUNK = 1280;     // 80 ms
  const CONTEXT = 480;    // amostras anteriores coladas na frente de cada pedaço
  const MEL_WIN = 76;     // quadros de mel por embedding
  const N_EMB = 16;       // embeddings que o classificador vê

  /* Economia de CPU no silêncio. O embedding é ~70% do custo e, com a sala quieta, não muda
     nada. Depois de ~1 s de silêncio (a janela inteira de mel quieta), ele deixa de ser
     calculado: entra no lugar uma cópia do último, marcada como "provisória". O mel continua
     sendo calculado a cada pedaço e fica guardado o bastante para refazer as 16 janelas; no
     primeiro som, os provisórios são recalculados de verdade antes da nota. Assim, com som
     por perto, as notas são exatamente as mesmas de sempre e o "Kora" depois do silêncio não se
     perde (tests/wakeword.test.js confere). Com os 16 iguais, nem o classificador roda. */
  const QUIET_RMS = 0.004;  // ~ -48 dBFS: abaixo disso o pedaço de 80 ms é silêncio
  const QUIET_CHUNKS = 12;  // pedaços quietos seguidos para a janela inteira ser silêncio

  /* Limiar por sensibilidade e quantos pedaços de 80 ms seguidos precisam passar dele.
     Vem da avaliação do treino (static/device/models/kora.avaliacao.json): 1 h de fala sem "Kora"
     cheia de palavras parecidas e ~2000 "Kora" no meio de frases, em vozes que o treino nunca ouviu.
     São dois testes: vozes espeak/MBROLA (robóticas) e vozes neurais Kokoro/Piper (mais naturais).
                       espeak/MBROLA          neurais
       baixa  0.88 x1: pega 33%, ~6 falsos/h   pega 24%, ~8 falsos/h
       média  0.67 x1: pega 50%, ~30 falsos/h  pega 42%, ~42 falsos/h
       alta   0.42 x1: pega 66%, ~86 falsos/h  pega 62%, ~106 falsos/h
     (o modelo anterior, com 0.9 / 0.7 / 0.5: 30% e 6/h · 51% e 32/h · 65% e 88/h no espeak e
     16% e 9/h · 35% e 42/h · 51% e 110/h nas neurais: o novo pega mais sem disparar mais).
     Os falsos disparos são barrados pela checagem na nuvem (a transcrição tem que começar
     com "Kora"), mas cada um gasta uma transcrição. Treine com as suas gravações para melhorar. */
  const SENSITIVITY = {
    baixa: { threshold: 0.88, consecutive: 1 },
    media: { threshold: 0.67, consecutive: 1 },
    alta: { threshold: 0.42, consecutive: 1 },
  };

  class WakeModel {
    /* ort: onnxruntime (web ou node). base: pasta dos modelos (URL no navegador, caminho no Node).
       clsUrl (opcional): de onde baixar o kora.onnx, por exemplo o modelo aprendido com o uso
       (/api/wakeword/kora.onnx). Se falhar, usa o kora.onnx da pasta base. */
    static async create(ort, base, options = {}, clsUrl = null) {
      const load = (name) => ort.InferenceSession.create(base + name, options);
      const cls = clsUrl ? ort.InferenceSession.create(clsUrl, options).catch(() => load("kora.onnx")) : load("kora.onnx");
      const [mel, emb, c] = await Promise.all([load("melspectrogram.onnx"), load("embedding_model.onnx"), cls]);
      const m = new WakeModel(ort, mel, emb, c);
      m.options = options;
      return m;
    }

    /* Troca só o classificador (o kora.onnx) sem perder o que já ouviu: usado quando o
       retreino de madrugada gera um modelo melhor. Se o novo não carregar, fica com o atual. */
    async swapClassifier(url) {
      const s = await this.ort.InferenceSession.create(url, this.options || {});
      const old = this.sCls;
      this.sCls = s;
      // solta o antigo depois: pode haver uma nota sendo calculada com ele agora
      if (old && old.release) setTimeout(() => { try { Promise.resolve(old.release()).catch(() => {}); } catch {} }, 5000);
    }
    constructor(ort, mel, emb, cls) {
      this.ort = ort;
      this.gate = true;                     // false: calcula tudo sempre (para comparar)
      this.sMel = mel; this.sEmb = emb; this.sCls = cls;
      this.name = "modelo “Kora” (openWakeWord)";
      this.reset();
    }
    reset() {
      this.pending = new Float32Array(0);   // amostras esperando completar 1280
      this.prev = new Float32Array(CONTEXT);
      this.mel = [];                        // últimos quadros de mel (Float32Array(32) cada)
      this.emb = [];                        // últimos embeddings (Float32Array(96) cada)
      this.melEnd = 0;                      // quadros de mel calculados desde o reset
      this.embEnd = [];                     // melEnd de quando cada embedding foi feito
      this.embProv = [];                    // true: cópia provisória (silêncio), recalcular se vier som
      this.score = 0;
      this.run = 0;                         // pedaços seguidos acima do limiar
      this.quiet = 0;                       // pedaços quietos seguidos
      this.same = 0;                        // embeddings provisórios seguidos
      this.saved = 0;                       // embeddings que nunca precisaram ser calculados (para medir)
    }

    async embed(end) {
      // janela de 76 quadros de mel que termina no quadro `end` (contado desde o reset)
      const first = this.mel.length - (this.melEnd - end) - MEL_WIN;
      const win = new Float32Array(MEL_WIN * 32);
      for (let i = 0; i < MEL_WIN; i++) win.set(this.mel[first + i], i * 32);
      const e = await this.sEmb.run({ input_1: new this.ort.Tensor("float32", win, [1, MEL_WIN, 32, 1]) });
      return Float32Array.from(e[this.sEmb.outputNames[0]].data);
    }

    /* frame: Float32Array em -1..1 a 16 kHz, de qualquer tamanho. Devolve as notas
       calculadas (uma a cada 80 ms completos; pode ser nenhuma). */
    async push(frame) {
      const all = new Float32Array(this.pending.length + frame.length);
      all.set(this.pending, 0);
      all.set(frame, this.pending.length);
      const scores = [];
      let off = 0;
      for (; off + CHUNK <= all.length; off += CHUNK) {
        scores.push(await this.step(all.subarray(off, off + CHUNK)));
      }
      this.pending = all.slice(off);
      return scores;
    }

    async step(chunk) {
      const ort = this.ort;
      let ss = 0;
      for (let i = 0; i < CHUNK; i++) ss += chunk[i] * chunk[i];
      this.quiet = ss < QUIET_RMS * QUIET_RMS * CHUNK ? this.quiet + 1 : 0;
      const x = new Float32Array(CONTEXT + CHUNK);
      x.set(this.prev, 0);
      x.set(chunk, CONTEXT);
      this.prev = chunk.slice(CHUNK - CONTEXT);
      for (let i = 0; i < x.length; i++) x[i] *= 32767;   // o openWakeWord trabalha na escala do int16
      const m = await this.sMel.run({ input: new ort.Tensor("float32", x, [1, x.length]) });
      const mel = m[this.sMel.outputNames[0]].data;      // [1, 1, 8, 32]
      for (let f = 0; f + 32 <= mel.length; f += 32) {
        const q = new Float32Array(32);
        for (let b = 0; b < 32; b++) q[b] = mel[f + b] / 10 + 2;
        this.mel.push(q);
        this.melEnd++;
      }
      // guarda mel para refazer as 16 janelas (76 + 15 pedaços de 8 quadros)
      const keep = MEL_WIN + (N_EMB - 1) * 8 + 8;
      if (this.mel.length > keep) this.mel.splice(0, this.mel.length - keep);
      if (this.melEnd < MEL_WIN) return (this.score = 0);

      const prov = this.gate && this.quiet >= QUIET_CHUNKS && this.emb.length >= N_EMB;
      if (prov) {
        this.emb.push(this.emb[this.emb.length - 1]);   // silêncio: cópia do anterior (nunca é alterado)
        this.embProv.push(true);
        this.same++;
      } else {
        // veio som: refaz de verdade os provisórios que ainda estão na janela do classificador
        for (let j = 0; j < this.emb.length; j++) {
          if (this.embProv[j]) {
            this.emb[j] = await this.embed(this.embEnd[j]);
            this.embProv[j] = false;
          }
        }
        this.emb.push(await this.embed(this.melEnd));
        this.embProv.push(false);
        this.same = 0;
      }
      this.embEnd.push(this.melEnd);
      if (this.emb.length > N_EMB) {
        if (this.embProv[0]) this.saved++;
        this.emb.shift(); this.embEnd.shift(); this.embProv.shift();
      }
      if (this.emb.length < N_EMB) return (this.score = 0);
      if (prov && this.same >= N_EMB) return this.score;   // os 16 iguais: a mesma nota de antes

      const feats = new Float32Array(N_EMB * 96);
      this.emb.forEach((v, i) => feats.set(v, i * 96));
      const c = await this.sCls.run({ input: new ort.Tensor("float32", feats, [1, N_EMB, 96]) });
      this.score = c[this.sCls.outputNames[0]].data[0];
      return this.score;
    }

    /* Decide se acordou com a nota mais recente. extra: soma no limiar (ex.: enquanto a Kora fala). */
    check(score, sensitivity = "media", extra = 0) {
      const lv = SENSITIVITY[sensitivity] || SENSITIVITY.media;
      this.run = score >= Math.min(0.98, lv.threshold + extra) ? this.run + 1 : 0;
      if (this.run >= lv.consecutive) { this.run = 0; return true; }
      return false;
    }
  }

  const api = { WakeModel, SENSITIVITY, SR, CHUNK };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.KoraWakeModel = api;
})(typeof window !== "undefined" ? window : globalThis);
