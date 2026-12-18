/* Hardware de áudio da caixinha, simulado no navegador:
 *   Mic      microfone + cancelamento de eco (AEC), supressão de ruído e ganho
 *            automático do próprio navegador (no aparelho: ESP-SR AFE), entregando
 *            quadros de 16 kHz, com 4 s de "memória" para não perder o começo da fala.
 *   Speaker  alto-falante: toca PCM 16 bits assim que chega (como o I2S do aparelho),
 *            ou MP3 quando a nuvem só tem MP3 (edge-tts).
 *   earcon   bipes curtos de estado.
 */
(function (root) {
  "use strict";

  const SR_IN = 16000;
  const FRAME = 512;

  /* ---------------------------------------------------------------- Mic */
  class Mic {
    constructor(ctx, { preRollSeconds = 4 } = {}) {
      this.ctx = ctx;
      this.ring = [];                  // [{i, data}] últimos quadros
      this.ringMax = Math.ceil((preRollSeconds * SR_IN) / FRAME);
      this.index = -1;                 // número do último quadro recebido
      this.onFrame = null;
      this.level = 0;                  // nível RMS (para o medidor)
      this.stream = null;
      this.settings = {};
    }

    async start() {
      this.stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,      // tira a própria voz da Kora do microfone
          noiseSuppression: true,
          autoGainControl: true,
          channelCount: 1,
        },
      });
      const track = this.stream.getAudioTracks()[0];
      this.settings = track.getSettings ? track.getSettings() : {};
      await this.ctx.audioWorklet.addModule("/static/device/capture-worklet.js");
      this.source = this.ctx.createMediaStreamSource(this.stream);
      this.node = new AudioWorkletNode(this.ctx, "kora-capture");
      this.node.port.onmessage = (ev) => this.push(ev.data);
      this.source.connect(this.node);
      // o nó precisa de uma saída ligada para o Chrome chamar process(); ganho 0 = mudo
      this.sink = this.ctx.createGain();
      this.sink.gain.value = 0;
      this.node.connect(this.sink).connect(this.ctx.destination);
    }

    push(data) {
      this.index++;
      let sum = 0;
      for (let i = 0; i < data.length; i += 4) sum += data[i] * data[i];
      this.level = Math.sqrt(sum / (data.length / 4));
      this.ring.push({ i: this.index, data });
      if (this.ring.length > this.ringMax) this.ring.shift();
      if (this.onFrame) this.onFrame(data, this.index);
    }

    /* Quadros guardados a partir do quadro `from` (o que ainda estiver na memória). */
    since(from) {
      return this.ring.filter((f) => f.i >= from).map((f) => f.data);
    }

    setEnabled(on) {
      if (this.stream) this.stream.getAudioTracks().forEach((t) => { t.enabled = on; });
    }

    get echoCancellation() {
      return this.settings.echoCancellation;
    }
  }

  /* Junta quadros Float32 de 16 kHz num WAV PCM 16 bits mono. */
  function encodeWav(frames, sampleRate = SR_IN) {
    const n = frames.reduce((a, f) => a + f.length, 0);
    const buf = new ArrayBuffer(44 + n * 2);
    const v = new DataView(buf);
    const str = (o, s) => { for (let i = 0; i < s.length; i++) v.setUint8(o + i, s.charCodeAt(i)); };
    str(0, "RIFF"); v.setUint32(4, 36 + n * 2, true); str(8, "WAVE");
    str(12, "fmt "); v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true);
    v.setUint32(24, sampleRate, true); v.setUint32(28, sampleRate * 2, true);
    v.setUint16(32, 2, true); v.setUint16(34, 16, true);
    str(36, "data"); v.setUint32(40, n * 2, true);
    let o = 44;
    for (const f of frames) {
      for (let i = 0; i < f.length; i++, o += 2) {
        const s = Math.max(-1, Math.min(1, f[i]));
        v.setInt16(o, s < 0 ? s * 0x8000 : s * 0x7fff, true);
      }
    }
    return new Uint8Array(buf);
  }

  function bytesToB64(bytes) {
    let s = "";
    for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
    return btoa(s);
  }

  function b64ToBytes(b64) {
    const bin = atob(b64);
    const out = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
    return out;
  }

  /* ---------------------------------------------------------------- Speaker */
  class Speaker {
    constructor(ctx, audioEl) {
      this.ctx = ctx;
      this.el = audioEl;                       // só para MP3
      this.gain = ctx.createGain();
      this.gain.connect(ctx.destination);
      this.volume = 1;
      this.ducked = false;
      this.speaking = false;
      this.onSpeaking = null;                  // (bool) => void
      this.reset();
      this.onPlaying = () => this.setSpeaking(true);
      this.onEnded = () => { this.mp3Playing = false; this.maybeEnd(); };
      this.el.addEventListener("playing", this.onPlaying);
      this.el.addEventListener("ended", this.onEnded);
    }

    /* A caixinha religou (microfone caiu, áudio fechou): este alto-falante sai de uso. Solta o
       <audio>, que o próximo vai usar, para não avisar em dobro nem prender o áudio antigo. */
    destroy() {
      this.onSpeaking = null;
      this.stop();
      this.el.removeEventListener("playing", this.onPlaying);
      this.el.removeEventListener("ended", this.onEnded);
      try { this.gain.disconnect(); } catch {}
    }

    reset() {
      this.sources = new Set();
      this.nextTime = 0;
      this.ended = true;
      this.gotAudio = false;
      this.mp3 = null;                         // {ms, sb, queue}
      this.mp3Playing = false;
      this.oddByte = null;
      this.utterances = 0;
      clearTimeout(this.startTimer);
    }

    setSpeaking(on) {
      if (on === this.speaking) return;
      this.speaking = on;
      if (this.onSpeaking) this.onSpeaking(on);
    }

    /* Começa uma resposta nova (para tudo que estava tocando). */
    begin() {
      this.stop();
      this.ended = false;
    }

    pushPcm(bytes, sampleRate) {
      if (this.oddByte !== null) {             // pedaço anterior terminou no meio de uma amostra
        const b = new Uint8Array(bytes.length + 1);
        b[0] = this.oddByte; b.set(bytes, 1); bytes = b; this.oddByte = null;
      }
      if (bytes.length % 2) { this.oddByte = bytes[bytes.length - 1]; bytes = bytes.subarray(0, bytes.length - 1); }
      const n = bytes.length / 2;
      if (!n) return;
      const dv = new DataView(bytes.buffer, bytes.byteOffset, bytes.length);
      const buf = this.ctx.createBuffer(1, n, sampleRate);
      const ch = buf.getChannelData(0);
      for (let i = 0; i < n; i++) ch[i] = dv.getInt16(i * 2, true) / 32768;
      const src = this.ctx.createBufferSource();
      src.buffer = buf;
      src.connect(this.gain);
      const now = this.ctx.currentTime;
      // primeira amostra: 40 ms de folga para não engasgar se o próximo pedaço atrasar
      const at = Math.max(now + (this.gotAudio ? 0.005 : 0.04), this.nextTime);
      src.start(at);
      this.nextTime = at + buf.duration;
      this.sources.add(src);
      src.onended = () => { this.sources.delete(src); this.maybeEnd(); };
      if (!this.gotAudio) {
        this.gotAudio = true;
        this.startTimer = setTimeout(() => this.setSpeaking(true), Math.max(0, (at - now) * 1000));
      }
    }

    pushMp3(bytes) {
      if (!this.mp3) {
        this.mp3 = { queue: [], sb: null, ms: null };
        if (window.MediaSource && MediaSource.isTypeSupported("audio/mpeg")) {
          const ms = new MediaSource();
          this.mp3.ms = ms;
          const url = this.objectUrl(ms);
          this.el.src = url;
          ms.addEventListener("sourceopen", () => {
            if (this.url === url) this.releaseUrl();   // já ligado ao <audio>: o endereço pode ser solto
            if (!this.mp3 || this.mp3.ms !== ms) return;
            this.mp3.sb = ms.addSourceBuffer("audio/mpeg");
            this.mp3.sb.mode = "sequence";
            this.mp3.sb.addEventListener("updateend", () => this.pumpMp3());
            this.pumpMp3();
          }, { once: true });
          this.playEl();
        }
      }
      this.mp3.queue.push(bytes);
      this.gotAudio = true;
      this.pumpMp3();
    }

    pumpMp3() {
      const m = this.mp3;
      if (!m || !m.ms || !m.sb || m.sb.updating) return;
      if (m.queue.length) {
        const total = m.queue.reduce((a, b) => a + b.length, 0);
        const all = new Uint8Array(total);
        let o = 0;
        for (const b of m.queue) { all.set(b, o); o += b.length; }
        m.queue = [];
        try { m.sb.appendBuffer(all); } catch {}
      } else if (this.ended && m.ms.readyState === "open") {
        try { m.ms.endOfStream(); } catch {}
      }
    }

    playEl() {
      this.mp3Playing = true;
      this.el.volume = this.ducked ? Math.min(this.volume, 0.15) : this.volume;
      this.el.play().catch(() => {});
    }

    /* A nuvem terminou de mandar áudio desta resposta. */
    end() {
      this.ended = true;
      if (this.mp3 && !this.mp3.ms && this.mp3.queue.length) {   // sem MediaSource: toca o arquivo inteiro
        this.el.src = this.objectUrl(new Blob(this.mp3.queue, { type: "audio/mpeg" }));
        this.mp3.queue = [];
        this.playEl();
      }
      this.pumpMp3();
      this.maybeEnd();
    }

    maybeEnd() {
      if (this.ended && !this.sources.size && !this.mp3Playing && !this.utterances) this.setSpeaking(false);
    }

    /* Reserva quando a voz da nuvem falha: voz do próprio navegador. */
    speakBrowser(text) {
      if (!("speechSynthesis" in window)) return;
      const u = new SpeechSynthesisUtterance(text);
      u.lang = "pt-BR";
      u.volume = this.volume;
      const v = speechSynthesis.getVoices().find((x) => /^pt(-|_)BR/i.test(x.lang));
      if (v) u.voice = v;
      this.utterances++;
      this.keep = (this.keep || []).concat(u);   // Chrome perde o onend se o objeto for coletado
      u.onstart = () => this.setSpeaking(true);
      u.onend = u.onerror = () => { this.utterances = Math.max(0, this.utterances - 1); this.maybeEnd(); };
      speechSynthesis.speak(u);
    }

    /* Cada resposta em MP3 cria um endereço blob: para o áudio dela. Sem soltar, o navegador
       guarda o áudio de todas as respostas até a página fechar (a caixinha fica dias aberta). */
    objectUrl(obj) {
      this.releaseUrl();
      this.url = URL.createObjectURL(obj);
      return this.url;
    }

    releaseUrl() {
      if (this.url) { URL.revokeObjectURL(this.url); this.url = null; }
    }

    stop() {
      for (const s of this.sources) { s.onended = null; try { s.stop(); } catch {} }
      try { this.el.pause(); } catch {}
      if (this.el.src) { this.el.removeAttribute("src"); this.el.load(); }
      this.releaseUrl();
      if ("speechSynthesis" in window) speechSynthesis.cancel();
      this.keep = [];
      this.reset();
      this.setSpeaking(false);
    }

    setVolume(v) {
      this.volume = v;
      if (!this.ducked) this.applyVolume();
    }

    /* Abaixa a voz quando ouve "Kora" (como a Alexa) e volta depois. */
    duck(on) {
      if (this.ducked === on) return;
      this.ducked = on;
      this.applyVolume();
    }

    applyVolume() {
      const v = this.ducked ? Math.min(this.volume, 0.15) : this.volume;
      this.gain.gain.setTargetAtTime(v, this.ctx.currentTime, 0.03);
      this.el.volume = v;
    }
  }

  function earcon(ctx, freq = 880, ms = 90, volume = 1) {
    if (!ctx || ctx.state !== "running") return;
    const o = ctx.createOscillator(), g = ctx.createGain();
    o.frequency.value = freq; o.type = "sine";
    g.gain.setValueAtTime(0.0001, ctx.currentTime);
    g.gain.exponentialRampToValueAtTime(0.12 * volume + 0.0001, ctx.currentTime + 0.015);
    g.gain.exponentialRampToValueAtTime(0.0001, ctx.currentTime + ms / 1000);
    o.connect(g).connect(ctx.destination);
    o.start(); o.stop(ctx.currentTime + ms / 1000 + 0.02);
  }

  root.KoraAudio = { Mic, Speaker, encodeWav, bytesToB64, b64ToBytes, earcon, SR_IN, FRAME };
})(window);
