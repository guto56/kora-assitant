/* Rádio e sons para dormir da caixinha.
 *   Rádio: toca o endereço da rádio (achado pela nuvem no radio-browser.info) num <audio>.
 *          Se um endereço falhar, tenta o próximo da lista.
 *   Sons:  chuva, mar, ventilador, ruído branco/rosa/marrom, gerados aqui mesmo no navegador
 *          (WebAudio), sem baixar nada e sem internet.
 * Os dois aceitam hora para desligar ("desliga em 30 minutos"), com o volume caindo devagar no
 * fim. A nuvem só manda a ordem:
 *   {"t":"acao","tipo":"midia","ordem":"radio","nome":"…","urls":["…"],"segundos":0}
 *   {"t":"acao","tipo":"midia","ordem":"som","som":"chuva","nome":"som de chuva","segundos":3600}
 *   {"t":"acao","tipo":"midia","ordem":"desligar_em","segundos":1800}
 *   {"t":"acao","tipo":"midia","ordem":"parar"}
 * e recebe de volta, em cada pedido, o que está tocando (para "que rádio é essa?").
 */
(function (root) {
  "use strict";

  const FADE_MS = 20000;                 // nos últimos 20 s antes de desligar, o volume vai caindo
  const DUCK = 0.08;                     // volume enquanto a Kora ouve ou fala
  const RADIO_ESTAVEL_MS = 30000;        // rádio que tocou 30 s e caiu: reconecta em vez de desistir
  const SONS = {
    // nivel: volume relativo, para os sons parecerem igualmente altos
    branco: { ruido: "branco", filtro: ["lowpass", 9000], nivel: 0.22 },
    rosa: { ruido: "rosa", filtro: null, nivel: 0.45 },
    marrom: { ruido: "marrom", filtro: null, nivel: 0.9 },
    chuva: { ruido: "rosa", filtro: ["highpass", 500], nivel: 0.6, gotas: true },
    mar: { ruido: "marrom", filtro: ["lowpass", 1200], nivel: 1.0, ondas: 0.08 },
    ventilador: { ruido: "marrom", filtro: ["lowpass", 700], nivel: 1.0 },
  };

  /** Ruído com o "jeito" pedido. rand() devolve 0..1 (nos testes é fixo). */
  function gerarRuido(tipo, n, rand = Math.random) {
    // gera um pouco a mais e emenda o fim no começo (o buffer toca em loop): 50 ms de transição
    const f = Math.min(Math.floor(n / 4), 2205);
    const m = n + f;
    const raw = new Float32Array(m);
    if (tipo === "rosa") {
      // filtro de Paul Kellet (o clássico para ruído rosa)
      let b0 = 0, b1 = 0, b2 = 0, b3 = 0, b4 = 0, b5 = 0, b6 = 0;
      for (let i = 0; i < m; i++) {
        const w = rand() * 2 - 1;
        b0 = 0.99886 * b0 + w * 0.0555179; b1 = 0.99332 * b1 + w * 0.0750759;
        b2 = 0.969 * b2 + w * 0.153852; b3 = 0.8665 * b3 + w * 0.3104856;
        b4 = 0.55 * b4 + w * 0.5329522; b5 = -0.7616 * b5 - w * 0.016898;
        raw[i] = (b0 + b1 + b2 + b3 + b4 + b5 + b6 + w * 0.5362) * 0.11;
        b6 = w * 0.115926;
      }
    } else if (tipo === "marrom") {
      let last = 0;
      for (let i = 0; i < m; i++) {
        last = (last + 0.02 * (rand() * 2 - 1)) / 1.02;
        raw[i] = last * 3.5;
      }
    } else {
      for (let i = 0; i < m; i++) raw[i] = rand() * 2 - 1;
    }
    // saída = raw[f..n) e, no fim, raw[n..n+f) se transformando em raw[0..f): o último pedaço
    // termina onde o primeiro começa, então o loop não estala
    const out = raw.slice(f, f + n);
    for (let i = 0; i < f; i++) {
      const a = (i + 1) / f;
      out[n - f + i] = raw[n + i] * (1 - a) + raw[i] * a;
    }
    return out;
  }

  /** Gotas de chuva: estalos curtos espalhados por cima do ruído. */
  function somarGotas(out, sr, rand = Math.random) {
    const n = out.length;
    const qtd = Math.round((n / sr) * 25);          // ~25 gotas por segundo
    for (let k = 0; k < qtd; k++) {
      const at = Math.floor(rand() * n), len = Math.floor(sr * (0.004 + rand() * 0.01)), amp = 0.05 + rand() * 0.2;
      for (let i = 0; i < len && at + i < n; i++) out[at + i] += (rand() * 2 - 1) * amp * (1 - i / len);
    }
    return out;
  }

  class Midia {
    constructor({ ctx = null, criarAudio = null, now = null, onChange = null, log = null } = {}) {
      this.ctx = ctx;
      this.criarAudio = criarAudio || (() => new Audio());
      this.now = now || (() => Date.now());
      this.onChange = onChange || (() => {});
      this.log = log || (() => {});
      this.atual = null;                 // {tipo, nome, som?, urls?, ate}
      this.volume = 1;
      this.ducked = false;
      this.el = null;
      this.nodes = null;
      this.buffers = {};
    }

    /* ---------- o que está tocando */
    estado() {
      if (!this.atual) return null;
      const { tipo, nome, som, ate } = this.atual;
      return { tipo, nome, som: som || "", ate: ate || 0 };
    }

    /* ---------- ordens da nuvem */
    aplicar(acao) {
      const segundos = Math.max(0, +acao.segundos || 0);
      if (acao.ordem === "radio") return this.radio(acao.urls || [], acao.nome || "rádio", segundos);
      if (acao.ordem === "som") return this.som(acao.som || "chuva", acao.nome || "", segundos);
      if (acao.ordem === "desligar_em") return this.desligarEm(segundos);
      if (acao.ordem === "parar") return this.parar();
      return false;
    }

    radio(urls, nome, segundos = 0) {
      const lista = (urls || []).map(String).filter((u) => /^https?:\/\//i.test(u));
      if (!lista.length) return false;
      this.parar(true);
      this.atual = { tipo: "radio", nome: String(nome), urls: lista, i: 0, ate: segundos ? this.now() + segundos * 1000 : 0 };
      this._tocarUrl();
      this.onChange();
      return true;
    }

    _tocarUrl() {
      const a = this.atual;
      if (!a || a.tipo !== "radio") return;
      const url = a.urls[a.i];
      const el = this.criarAudio();
      this.el = el;
      el.preload = "none";
      el.src = url;
      const falhou = () => {
        if (this.el !== el || this.atual !== a) return;     // já trocou de rádio
        // tocou um bom tempo e o sinal caiu: reconecta no mesmo endereço
        if (a.tocouEm && this.now() - a.tocouEm >= RADIO_ESTAVEL_MS) {
          a.tocouEm = 0;
          this.log(`Rádio: o sinal de ${a.nome} caiu, reconectando.`);
          this._tocarUrl();
          return;
        }
        a.tocouEm = 0;
        a.i++;
        if (a.i < a.urls.length) { this.log(`Rádio: endereço ${a.i} falhou, tentando outro.`); this._tocarUrl(); }
        else { this.log(`Rádio: não consegui tocar ${a.nome}.`); this.parar(); if (this.onFalha) this.onFalha(a); }
      };
      el.onerror = falhou;
      el.onended = falhou;                                    // stream que cai no meio
      el.onplaying = () => { if (this.el === el && this.atual === a && !a.tocouEm) a.tocouEm = this.now(); };
      this._aplicarVolume();
      const p = el.play && el.play();
      if (p && p.catch) p.catch((e) => { if (!e || e.name !== "AbortError") falhou(); });
    }

    som(som, nome = "", segundos = 0) {
      const cfg = SONS[som];
      if (!cfg || !this.ctx) return false;
      this.parar(true);
      this.atual = { tipo: "som", som, nome: String(nome || som), ate: segundos ? this.now() + segundos * 1000 : 0 };
      const ctx = this.ctx;
      const sr = ctx.sampleRate || 44100;
      let buf = this.buffers[som];
      if (!buf) {
        const dados = gerarRuido(cfg.ruido, Math.floor(sr * 6));   // 6 s em loop
        if (cfg.gotas) somarGotas(dados, sr);
        buf = ctx.createBuffer(1, dados.length, sr);
        buf.getChannelData(0).set(dados);
        this.buffers[som] = buf;
      }
      const src = ctx.createBufferSource();
      src.buffer = buf;
      src.loop = true;
      const gain = ctx.createGain();
      gain.gain.value = 0;
      let ponta = src;
      const nodes = { src, gain, extra: [] };
      if (cfg.filtro) {
        const f = ctx.createBiquadFilter();
        f.type = cfg.filtro[0]; f.frequency.value = cfg.filtro[1];
        ponta.connect(f); ponta = f; nodes.extra.push(f);
      }
      if (cfg.ondas) {
        // ondas do mar: o volume sobe e desce devagar (uma onda a cada ~12 s)
        const onda = ctx.createGain();
        onda.gain.value = 0.6;
        const lfo = ctx.createOscillator(), prof = ctx.createGain();
        lfo.frequency.value = cfg.ondas; prof.gain.value = 0.4;
        lfo.connect(prof).connect(onda.gain);
        lfo.start();
        ponta.connect(onda); ponta = onda; nodes.extra.push(onda, lfo, prof);
        nodes.lfo = lfo;
      }
      ponta.connect(gain).connect(ctx.destination);
      src.start();
      this.nodes = nodes;
      this._aplicarVolume(true);
      this.onChange();
      return true;
    }

    desligarEm(segundos) {
      if (!this.atual || !(segundos > 0)) return false;
      this.atual.ate = this.now() + segundos * 1000;
      this.onChange();
      return true;
    }

    parar(silencioso = false) {
      const tinha = !!this.atual;
      if (this.el) {
        const el = this.el;
        this.el = null;
        el.onerror = el.onended = null;
        try { el.pause(); } catch {}
        try { el.removeAttribute ? el.removeAttribute("src") : (el.src = ""); if (el.load) el.load(); } catch {}
      }
      if (this.nodes) {
        const { src, lfo } = this.nodes;
        try { src.stop(); } catch {}
        try { if (lfo) lfo.stop(); } catch {}
        try { this.nodes.gain.disconnect(); } catch {}
        this.nodes = null;
      }
      this.atual = null;
      if (tinha && !silencioso) this.onChange();
      return tinha;
    }

    /* ---------- volume */
    setVolume(v) { this.volume = Math.max(0, Math.min(1, +v || 0)); this._aplicarVolume(); }

    duck(on) {
      on = !!on;
      if (on === this.ducked) return;
      this.ducked = on;
      this._aplicarVolume();
    }

    /** Fator 0..1 do fim gradual (1 = volume normal). */
    fade() {
      const a = this.atual;
      if (!a || !a.ate) return 1;
      const falta = a.ate - this.now();
      return Math.max(0, Math.min(1, falta / FADE_MS));
    }

    _alvo() {
      const nivel = this.atual && this.atual.tipo === "som" ? (SONS[this.atual.som] || {}).nivel || 0.5 : 1;
      const v = this.ducked ? Math.min(this.volume, DUCK) : this.volume;
      return v * nivel * this.fade();
    }

    _aplicarVolume(suave = false) {
      const v = this._alvo();
      if (this.el) { try { this.el.volume = Math.max(0, Math.min(1, v)); } catch {} }
      if (this.nodes && this.ctx) {
        const g = this.nodes.gain.gain;
        if (g.setTargetAtTime) g.setTargetAtTime(v, this.ctx.currentTime, suave ? 0.8 : 0.1);
        else g.value = v;
      }
    }

    /** Chamado a cada ~250 ms: desliga na hora marcada (com o volume caindo antes). */
    tick() {
      const a = this.atual;
      if (!a || !a.ate) return false;
      if (this.now() >= a.ate) { this.log(`Desliguei ${a.nome} na hora marcada.`); this.parar(); return true; }
      if (a.ate - this.now() <= FADE_MS) this._aplicarVolume();
      return false;
    }

    static label(e) {
      if (!e) return "";
      return e.tipo === "radio" ? `Rádio ${e.nome}` : e.nome.charAt(0).toUpperCase() + e.nome.slice(1);
    }
  }

  const api = { Midia, SONS, gerarRuido, somarGotas, FADE_MS, DUCK };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.KoraMidia = api;
})(typeof window !== "undefined" ? window : globalThis);
