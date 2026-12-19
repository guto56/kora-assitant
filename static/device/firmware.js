/* "Firmware" da caixinha, rodando no navegador.
 *
 * O que fica na caixinha (barato, roda num ESP32-S3 de verdade):
 *   microfone + eco/ruído  ->  VAD (quando começa e termina a fala)  ->  wake word "Kora"
 *   ->  grava o comando (com 4 s de memória, para não cortar o começo)  ->  manda o áudio
 *   ->  toca a resposta assim que chega  ->  LED, bipes, botões.
 * O que fica na nuvem (o servidor FastAPI): transcrição, OpenRouter, voz (ElevenLabs/Cartesia).
 *
 * Wake word: um modelo treinado só para "Kora" (static/device/wakeword.js, openWakeWord),
 * rodando aqui mesmo, quadro a quadro, como no chip. Quando ele dispara, o áudio vai para a
 * nuvem e a transcrição confirma que começou com "Kora" antes de responder (como a Alexa faz).
 * O reconhecimento do Chrome (static/wake.js) fica só de reserva, nos Ajustes ou se o modelo
 * não carregar.
 */
(function () {
  "use strict";

  const { Mic, Speaker, encodeWav, bytesToB64, b64ToBytes, earcon } = window.KoraAudio;
  const { SileroVAD, EnergyVAD, Segmenter, FRAME_MS } = window.KoraVAD;
  const { WakeModel } = window.KoraWakeModel;
  const { Timers } = window.KoraTimers;
  const { Midia } = window.KoraMidia;
  const { LeitorNdjson } = window.KoraNdjson;
  const $ = (id) => document.getElementById(id);

  const ARM_MS = 6000;          // "Kora" sozinho: espera o comando por 6 s
  const FOLLOW_UP_MS = 3500;    // depois de uma pergunta da Kora, 3,5 s para responder sem dizer "Kora"
  const LIVE_MS = 180000;       // modo conversa: no máximo 3 minutos
  const LIVE_ECHO_MS = 350;     // no modo conversa, espera a própria voz sumir antes de ouvir de novo
  const MAX_CAPTURE_MS = 28000; // a nuvem aceita até 30 s
  const TURN_STALL_MS = 45000;  // a resposta parou de chegar no meio: desiste (senão fica "Pensando…" para sempre)
  const ONLY_WAKE_MS = 1300;
  const WAKE_PREROLL_MS = 2000;  // áudio antes do disparo do modelo que vai junto para a nuvem    // fala curta sem nada depois de "Kora" = só chamou
  const ORT_DIST = "https://cdn.jsdelivr.net/npm/onnxruntime-web@1.31.1/dist/";
  const WAKE_COOLDOWN_MS = 2000; // depois de acordar, o modelo fica surdo por 2 s
  const WAKE_NEEDS_SPEECH = Math.round(1500 / 32);   // só vale se o VAD ouviu voz nos últimos 1,5 s

  /* ---------------------------------------------------------------- config salva */
  const SETTINGS_KEY = "kora.caixinha";
  const settings = Object.assign(
    { volume: 0.8, stt: "auto", sensitivity: "media", endSilence: "700", wakeSound: "on", followUp: "question", wakeEngine: "modelo",
      aprender: "chrome" },   // aprender o "Kora" com o uso: "chrome" (o Chrome confere), "nuvem" (só a transcrição), "off"
    JSON.parse(localStorage.getItem(SETTINGS_KEY) || "{}")
  );
  const save = () => localStorage.setItem(SETTINGS_KEY, JSON.stringify(settings));

  /* ---------------------------------------------------------------- estado */
  const S = {
    on: false, muted: false, error: "",
    wantOn: true,            // como uma Alexa: liga sozinha e volta ligada depois de qualquer queda
    booting: false, server: true, soundLocked: false,
    ctx: null, mic: null, speaker: null, vad: null, seg: null,
    health: null,
    capture: null,           // {from, hint, wakeKey, noWake, t}
    armedUntil: 0, followUpUntil: 0,
    liveUntil: 0,            // modo conversa (live): até quando ouve sem "Kora"
    liveEnd: false,          // os 3 minutos acabaram: avisa assim que estiver quieta
    liveLivre: false,        // este modo conversa veio do modo livre (Orla): acaba junto com ele
    liveStart: 0,
    liveEndLivre: "",        // por que o modo livre acabou ("parado", "tempo"...), para a frase do fim
    healthAt: 0,             // quando o último /api/health chegou
    avisosFalados: new Set(), // respostas atrasadas do Orla já faladas (o /api/health pode trazer de novo uma vez)
    lastSeg: null,           // último trecho de fala {start, end, at}
    turn: null,              // pedido em andamento
    lastReply: "",
    queue: [], busy: false,  // quadros esperando o VAD
    wake: null,              // modelo da wake word (null = usa o Chrome)
    wakeQueue: [], wakeBusy: false, wakeQuietUntil: 0, lastSpeech: -1e9,
    wakeAudio: null,         // o "Kora" dito sozinho, para mandar junto com o comando
    wakeMeta: null,          // nota e quadro do disparo desse "Kora" sozinho
    // aprender com o uso
    wakeScores: [],          // [{i, s}] notas recentes do modelo (~12 s), para saber se ele chegou perto
    lastWakeAt: 0,           // quando o modelo acordou pela última vez (Date.now)
    chromeKoraAt: 0,         // quando o Chrome ouviu "Kora" no começo de uma frase
    taughtKeys: new Set(),   // frases do Chrome já mandadas como "perdido"
    speakingEndedAt: 0,
    wakeVersao: null,        // versão do kora.onnx carregado (muda quando o retreino troca o modelo)
    aprendizado: null,       // resumo de /api/aprender para os Ajustes
    computador: null,        // resumo de /api/computador (app do Mac) para os Ajustes
  };

  /* ---------------------------------------------------------------- tela */
  function log(msg) {
    const el = $("log");
    el.textContent = (el.textContent + `[${new Date().toLocaleTimeString("pt-BR")}] ${msg}\n`).slice(-15000);
    el.scrollTop = el.scrollHeight;
  }
  const norm = (t) => String(t || "").toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "")
    .replace(/[^\w\s%]/g, " ").replace(/\s+/g, " ").trim();

  const LABELS = {
    ringing: "Tocando: diga “Kora, para” ou aperte o botão",
    off: "Desligada", boot: "Ligando…", idle: "Diga “Kora”", armed: "Pode falar…", followup: "Pode responder…", live: "Modo conversa: pode falar",
    capturing: "Ouvindo…", thinking: "Pensando…", speaking: "Falando…", muted: "Microfone desligado", error: "Erro",
    offline: "Sem conexão com o servidor, tentando de novo…", locked: "Toque em qualquer lugar para liberar o som",
  };
  function state() {
    if (!S.on) return S.error ? "error" : S.wantOn ? "boot" : "off";
    if (!S.server) return "offline";
    if (S.soundLocked) return "locked";
    if (S.muted) return "muted";
    if (S.capture) return "capturing";
    if (timers.ringing().length && !S.turn && !(S.speaker && S.speaker.speaking)) return "ringing";
    if (S.speaker && S.speaker.speaking) return "speaking";
    if (S.turn) return "thinking";
    if (Date.now() < S.armedUntil) return "armed";
    if (Date.now() < S.followUpUntil) return "followup";
    if (liveOn()) return "live";
    return "idle";
  }
  function render() {
    const st = state();
    document.body.dataset.state = st;
    $("status").textContent = st === "error" ? S.error
      : st === "ringing" ? `${timers.ringing().map(Timers.label).join(", ")}: diga “Kora, para” ou aperte o botão`
      : st === "live" ? `${LABELS.live} · ${liveLeft()}`
      : LABELS[st];
    document.body.classList.toggle("live", liveOn());
    $("power").textContent = S.wantOn ? "Desligar" : "Ligar a Kora";
    renderTimers();
  }

  /* ---------------------------------------------------------------- timers e alarmes (ficam no aparelho) */
  // rádio e sons (static/device/midia.js): antes dos timers, que já desenham a lista ao carregar
  const midia = new Midia({ onChange: () => render(), log: (m) => log(m) });
  midia.onFalha = (a) => { if (S.speaker) S.speaker.speakBrowser(`Não consegui tocar a rádio ${a.nome}.`); };
  const timers = new Timers({ onChange: () => renderTimers() });
  if (timers.missed.length) setTimeout(() => log(`Enquanto a página estava fechada acabou: ${timers.missed.map(Timers.label).join(", ")}.`), 0);

  let timersHtml = null;
  function renderTimers() {
    const el = $("timers");
    if (!el) return;
    const now = Date.now();
    const html = timers.items.map((i) => `<li class="${i.fim <= now ? "tocando" : ""}">${esc(Timers.label(i))}` +
      `<b>${i.fim <= now ? "tocando" : i.alarme ? new Date(i.fim).toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" }) : Timers.left(i, now)}</b>` +
      `<button data-id="${esc(i.id)}" title="Cancelar">×</button></li>`).join("") + midiaHtml(now);
    if (timersHtml !== html) { el.innerHTML = html; timersHtml = html; }   // roda a cada 0,5 s: só se mudou
  }

  /* ---------------------------------------------------------------- rádio e sons para dormir */
  function midiaHtml(now) {
    const e = midia.estado();
    if (!e) return "";
    const fim = e.ate ? `desliga em ${Timers.left({ fim: e.ate }, now)}` : "tocando";
    return `<li>${esc(Midia.label(e))}<b>${fim}</b><button data-id="midia" title="Parar">×</button></li>`;
  }
  function midiaTick() {
    midia.tick();
    // enquanto a Kora ouve, fala ou um alarme toca, a rádio/o som fica baixinho
    midia.duck(!!(S.capture || Date.now() < S.armedUntil || S.turn || (S.speaker && S.speaker.speaking) || timers.ringing().length));
  }

  let lastRing = 0;
  function timerTick() {
    midiaTick();
    const started = timers.tick();
    if (started.length) { log(`Acabou: ${started.map(Timers.label).join(", ")}.`); render(); }
    const ringing = timers.ringing();
    if (!ringing.length || !S.ctx) return;
    // enquanto alguém fala com a Kora o alarme fica quieto, para ela conseguir ouvir o "para"
    if (S.capture || Date.now() < S.armedUntil || S.turn || (S.speaker && S.speaker.speaking)) return;
    const now = Date.now();
    if (now - lastRing < 1400) return;
    lastRing = now;
    const vol = Math.max(0.35, settings.volume);
    const alarme = ringing.some((i) => i.alarme);
    earcon(S.ctx, alarme ? 660 : 880, 160, vol);
    setTimeout(() => earcon(S.ctx, alarme ? 880 : 880, 160, vol), 260);
    if (alarme) setTimeout(() => earcon(S.ctx, 990, 200, vol), 520);
  }

  function stopRinging() {
    const r = timers.stopRinging();
    if (r.length) log(`Parado: ${r.map(Timers.label).join(", ")}.`);
    render();
    return r.length > 0;
  }

  /* Modo livre (19/12): pedido que o Orla terminou depois dos 45 s. O /api/health traz a resposta em
     computador.avisos; com a Kora quieta, ela fala ("Terminei no computador. …") e o servidor tira da lista. */
  function checkAvisosPc() {
    const pc = S.health && S.health.computador;
    const avisos = (pc && pc.avisos) || [];
    if (!avisos.length || !S.on || !S.speaker || S.lembrete) return;
    if (S.capture || Date.now() < S.armedUntil || S.turn || S.speaker.speaking || timers.ringing().length) return;
    const a = avisos[0];
    if (S.avisosFalados.has(a.id)) return;
    S.avisosFalados.add(a.id);
    S.lembrete = "pc:" + a.id;
    log(`Computador terminou: ${a.texto}`);
    send({}, `/api/aviso/${encodeURIComponent(a.id)}/falar`, "(computador)", performance.now())
      .finally(() => { S.lembrete = null; });
  }

  /* Lembretes ficam no servidor: o /api/health traz os que já deram a hora. Com a Kora quieta,
     toca um aviso e pede para o servidor falar o lembrete (ele tira da lista ao falar). */
  function checkLembretes() {
    const due = (S.health && S.health.lembretes) || [];
    if (!due.length || !S.on || !S.speaker || S.lembrete) return;
    if (S.capture || Date.now() < S.armedUntil || S.turn || S.speaker.speaking || timers.ringing().length) return;
    const l = due[0];
    S.lembrete = l.id;
    log(`Lembrete: ${l.texto}`);
    if (S.ctx) {
      const vol = Math.max(0.35, settings.volume);
      earcon(S.ctx, 784, 140, vol);
      setTimeout(() => earcon(S.ctx, 1047, 220, vol), 200);
    }
    setTimeout(() => {
      send({}, `/api/lembretes/${encodeURIComponent(l.id)}/tocar`, "(lembrete)", performance.now())
        .finally(() => { S.lembrete = null; });
    }, 650);
  }

  /** O que a nuvem precisa saber do aparelho em cada pedido. */
  function estado() {
    return {
      timers: timers.running().map(({ id, nome, alarme, fim, repetir }) => ({ id, nome, alarme, fim, repetir })),
      tocando: timers.ringing().length > 0,
      falando: !!(S.speaker && S.speaker.speaking),
      conversa: liveOn(),
      midia: midia.estado(),
    };
  }

  function applyAction(ev) {
    if (ev.tipo === "timer") {
      const it = timers.add(ev);
      if (it) log(`${Timers.label(it)}: ${it.alarme ? "às " + new Date(it.fim).toLocaleTimeString("pt-BR") : Timers.left(it, Date.now())}.`);
    } else if (ev.tipo === "cancelar_timer") {
      timers.cancel(ev.ids);
    } else if (ev.tipo === "parar") {
      if (!stopRinging()) midia.parar();
      if (S.speaker) S.speaker.stop();
    } else if (ev.tipo === "midia") {
      if (ev.ordem === "som" || ev.ordem === "radio") midia.setVolume(settings.volume);
      midia.aplicar(ev);
      midiaTick();                       // já começa baixinho enquanto a Kora responde
    } else if (ev.tipo === "volume") {
      setVolume(ev.valor != null ? +ev.valor : settings.volume + (+ev.delta || 0));
    } else if (ev.tipo === "conversa") {
      if (ev.ligar) {
        S.liveUntil = Date.now() + (+ev.segundos || LIVE_MS / 1000) * 1000;
        S.liveEnd = false;
        S.liveLivre = !!ev.livre;
        S.liveStart = Date.now();
        S.liveEndLivre = "";
        log(`Modo conversa ligado: ouvindo sem “Kora” por ${Math.round((S.liveUntil - Date.now()) / 60000)} minutos.`);
      } else {
        stopLive("encerrado por voz");
      }
    }
    render();
  }

  /* ---------------------------------------------------------------- histórico (30 min, como a página clássica) */
  const History = {
    KEY: "kora.history",
    get() {
      try {
        const h = JSON.parse(sessionStorage.getItem(this.KEY) || "null");
        return h && Date.now() - h.ts < 30 * 60 * 1000 ? h.items : [];
      } catch { return []; }
    },
    add(user, assistant) {
      const items = [...this.get(), { role: "user", content: user }, { role: "assistant", content: assistant }].slice(-12);
      sessionStorage.setItem(this.KEY, JSON.stringify({ ts: Date.now(), items }));
    },
  };

  function beep(freq, ms) {
    if (settings.wakeSound === "on") earcon(S.ctx, freq, ms, settings.volume);
  }

  /* ---------------------------------------------------------------- ligar */
  async function powerOn() {
    if (S.on || S.booting) return;
    S.wantOn = true;
    S.booting = true;
    try { await boot(); } finally { S.booting = false; }
  }

  async function boot() {
    S.error = "";
    document.body.dataset.state = "boot";
    $("status").textContent = LABELS.boot;
    try {
      S.ctx = new (window.AudioContext || window.webkitAudioContext)();
      S.ctx.onstatechange = () => { S.soundLocked = S.ctx && S.ctx.state !== "running" && S.ctx.state !== "closed"; };
      // Sem um clique o Chrome pode deixar o som suspenso: tenta já e de novo no primeiro toque/tecla.
      // No modo caixinha (README) o Chrome abre com --autoplay-policy=no-user-gesture-required e nem precisa.
      await Promise.race([S.ctx.resume(), new Promise((r) => setTimeout(r, 300))]);
      S.speaker = new Speaker(S.ctx, $("player"));
      S.speaker.setVolume(settings.volume);
      S.speaker.onSpeaking = onSpeaking;
      midia.ctx = S.ctx;
      midia.buffers = {};
      S.mic = new Mic(S.ctx);
      await S.mic.start();
      S.ctx.resume().catch(() => {});
      S.soundLocked = S.ctx.state !== "running";
      const track = S.mic.stream.getAudioTracks()[0];
      if (track) track.onended = () => { if (S.on) restart("o microfone caiu"); };
    } catch (e) {
      S.error = e.name === "NotAllowedError" ? "Sem permissão de microfone: libere no cadeado da barra de endereço"
        : e.name === "NotFoundError" ? "Nenhum microfone encontrado, tentando de novo…" : "Microfone: " + e.message;
      if (S.error !== S.lastError) log(S.error);
      S.lastError = S.error;
      release();
      render();
      return;
    }
    S.lastError = "";
    S.seg = new Segmenter({ endSilenceMs: +settings.endSilence });
    // religar (microfone caiu, áudio fechou) reaproveita os modelos já carregados: criar sessões
    // novas a cada queda acumulava memória do WebAssembly numa caixinha que fica ligada o tempo todo
    S.vad = S.vad instanceof SileroVAD ? (S.vad.reset(), S.vad) : await loadVad();
    S.wake = settings.wakeEngine === "modelo" ? await wakeModel() : null;
    S.mic.onFrame = (data, i) => {
      S.queue.push([data, i]); pumpVad();
      if (S.wake) { S.wakeQueue.push([data, i]); pumpWake(); }
    };
    if (!S.wantOn) { release(); render(); return; }   // desligaram enquanto ligava
    S.on = true;
    $("power").textContent = "Desligar";
    panel();
    Ear.start();
    beep(660, 90); setTimeout(() => beep(990, 110), 110);
    log(`Caixinha ligada. VAD: ${S.vad.name}. Wake word: ${S.wake ? S.wake.name : "reconhecimento do Chrome"}. Eco do navegador: ${S.mic.echoCancellation === false ? "desligado" : "ligado"}.`);
    if (S.soundLocked) log("O Chrome segurou o som até o primeiro toque na página (no modo caixinha isso não acontece).");
    render();
  }

  function release() {
    interrupt();
    if (S.speaker) S.speaker.destroy();
    midia.parar();
    midia.ctx = null;
    Ear.stop();
    if (S.mic && S.mic.stream) S.mic.stream.getTracks().forEach((t) => { t.onended = null; t.stop(); });
    if (S.ctx) { S.ctx.onstatechange = null; S.ctx.close().catch(() => {}); }
    Object.assign(S, { on: false, ctx: null, mic: null, speaker: null, capture: null, armedUntil: 0, followUpUntil: 0,
                       liveUntil: 0, liveEnd: false,
                       queue: [], soundLocked: false, wake: null, wakeQueue: [], wakeAudio: null });
  }

  function powerOff() {
    S.wantOn = false;           // só o botão desliga; recarregou a página, liga de novo
    release();
    $("power").textContent = "Ligar a Kora";
    render();
  }

  function restart(why) {
    log(`Religando: ${why}.`);
    release();
    setTimeout(powerOn, 500);
  }

  /* Vigia: mantém a caixinha ligada e o servidor conectado, como uma Alexa. */
  async function watchdog() {
    if (S.wantOn && !S.on && !S.booting) powerOn();
    if (S.on && S.mic && S.mic.stream && !S.mic.stream.active) restart("o microfone parou");
    else if (S.on && S.ctx && S.ctx.state === "closed") restart("o áudio fechou");
    else if (S.on && S.ctx && S.ctx.state !== "running") S.ctx.resume().catch(() => {});
    const was = S.server;
    try {
      const r = await fetch("/api/health", { cache: "no-store", signal: AbortSignal.timeout(4000) });
      if (!r.ok) throw new Error(r.status);
      S.health = await r.json();
      S.healthAt = Date.now();
      S.server = true;
      if (!was) { log("Servidor de volta."); panel(); }
      updateWakeModel();
      checkLembretes();
      checkAvisosPc();
    } catch {
      S.server = false;
      if (was) log("Sem conexão com o servidor. Tento de novo a cada 3 segundos.");
    }
    render();
  }

  // O primeiro toque ou tecla em qualquer lugar libera o som se o Chrome tiver segurado.
  const unlock = () => {
    if (S.ctx && S.ctx.state !== "running") S.ctx.resume().then(() => { S.soundLocked = false; render(); }).catch(() => {});
    if (S.wantOn && !S.on && !S.booting) powerOn();
  };
  ["pointerdown", "keydown", "touchstart"].forEach((ev) => window.addEventListener(ev, unlock, { capture: true }));

  async function loadVad() {
    try {
      if (!window.ort) throw new Error("onnxruntime-web não carregou");
      ort.env.wasm.wasmPaths = ORT_DIST;
      ort.env.wasm.numThreads = 1;
      return await SileroVAD.create(ort, "/static/device/models/silero_vad.onnx", { executionProviders: ["wasm"] });
    } catch (e) {
      log("Silero VAD indisponível (" + e.message + "): usando VAD de energia.");
      return new EnergyVAD();
    }
  }

  async function loadWakeModel() {
    try {
      if (!window.ort) throw new Error("onnxruntime-web não carregou");
      ort.env.wasm.wasmPaths = ORT_DIST;
      const versao = S.health && S.health.wakeword ? S.health.wakeword.versao : String(Date.now());
      const m = await WakeModel.create(ort, "/static/device/models/", { executionProviders: ["wasm"] },
                                       "/api/wakeword/kora.onnx?v=" + encodeURIComponent(versao));
      S.wakeVersao = S.health && S.health.wakeword ? versao : null;
      return m;
    } catch (e) {
      log("Modelo da wake word indisponível (" + e.message + "): usando o reconhecimento do Chrome.");
      return null;
    }
  }

  /** O modelo do "Kora": o que já está carregado (zerado) ou um novo. */
  let wakeCache = null;
  async function wakeModel() {
    if (wakeCache) { wakeCache.reset(); return wakeCache; }
    wakeCache = await loadWakeModel();
    return wakeCache;
  }

  /* O retreino de madrugada trocou o modelo no servidor: baixa o novo sem desligar a caixinha. */
  async function updateWakeModel() {
    const w = S.health && S.health.wakeword;
    if (!S.wake || !w || !w.versao || w.versao === S.wakeVersao || S.capture || S.turn || S.swapping) return;
    if (S.wakeVersao === null) { S.wakeVersao = w.versao; return; }   // carregou antes do primeiro /api/health
    S.swapping = true;
    try {
      await S.wake.swapClassifier("/api/wakeword/kora.onnx?v=" + encodeURIComponent(w.versao));
      S.wakeVersao = w.versao;
      log(w.aprendido ? "Modelo do “Kora” atualizado: aprendeu com o seu uso." : "Modelo do “Kora” voltou ao original.");
      loadAprendizado();
    } catch (e) {
      log("Não consegui baixar o modelo novo do “Kora” (" + e.message + "). Sigo com o atual.");
      S.wakeVersao = w.versao;
    } finally {
      S.swapping = false;
    }
  }

  /* ---------------------------------------------------------------- wake word (modelo), a cada 80 ms */
  async function pumpWake() {
    if (S.wakeBusy) return;
    S.wakeBusy = true;
    try {
      while (S.wakeQueue.length && S.wake) {
        if (S.wakeQueue.length > 40) {           // atrasou demais: recomeça do agora
          S.wakeQueue.splice(0, S.wakeQueue.length - 4);
          S.wake.reset();
        }
        const [frame, i] = S.wakeQueue.shift();
        const scores = await S.wake.push(S.muted ? new Float32Array(frame.length) : frame);
        for (const sc of scores) onWakeScore(sc, i);
      }
    } catch (e) {
      log("Erro no modelo da wake word: " + e.message + ". Trocando para o reconhecimento do Chrome.");
      S.wake = null;
      wakeCache = null;   // estragou: na próxima vez carrega de novo
      Ear.start();
      panel();
    } finally {
      S.wakeBusy = false;
    }
  }

  function onWakeScore(score, i) {
    setBar("wakeBar", Math.round(score * 100));
    S.wakeScores.push({ i, s: score });
    if (S.wakeScores.length > 150) S.wakeScores.shift();
    if (S.muted || !S.on) return;
    // enquanto a própria Kora fala, o "Kora" dela não pode acordá-la: exige mais certeza
    const extra = S.speaker && S.speaker.speaking ? 0.2 : 0;
    if (!S.wake.check(score, settings.sensitivity, extra)) return;
    if (Date.now() < S.wakeQuietUntil) return;
    if (i - S.lastSpeech > WAKE_NEEDS_SPEECH) return;     // nenhuma voz: foi ruído
    if (S.capture && S.capture.verify) return;            // já está gravando um pedido com "Kora"
    S.wakeQuietUntil = Date.now() + WAKE_COOLDOWN_MS;
    S.lastWakeAt = Date.now();
    const lv = KoraWakeModel.SENSITIVITY[settings.sensitivity] || KoraWakeModel.SENSITIVITY.media;
    const threshold = Math.min(0.98, lv.threshold + extra);
    onWake("m" + i, "", `modelo, ${Math.round(score * 100)}%`, { score, i, at: Date.now(), threshold });
  }

  /* ---------------------------------------------------------------- VAD, quadro a quadro */
  async function pumpVad() {
    if (S.busy) return;
    S.busy = true;
    try {
      while (S.queue.length && S.vad) {
        if (S.queue.length > 60) S.queue.splice(0, S.queue.length - 60);   // atrasou demais: pula
        const [frame, i] = S.queue.shift();
        const p = S.muted ? 0 : await S.vad.prob(frame);
        if (p >= 0.5) S.lastSpeech = i;
        meter(p);
        const ev = S.seg.push(p, i);
        if (ev && ev.type === "start") onSpeechStart(ev);
        if (ev && ev.type === "end") onSpeechEnd(ev);
        if (S.capture && (i - S.capture.from) * FRAME_MS > MAX_CAPTURE_MS) {
          log("Fala longa demais: mandando o que ouvi.");
          finish({ start: S.capture.from, end: i, ms: MAX_CAPTURE_MS });
        }
      }
    } catch (e) {
      log("VAD erro: " + e.message + ". Trocando para o VAD de energia.");
      S.vad = new EnergyVAD();
      panel();
    } finally {
      S.busy = false;
    }
  }

  // As barrinhas mudam ~30 vezes por segundo: só mexe na tela quando o valor muda de verdade.
  const bars = {};
  function setBar(id, pct) {
    if (bars[id] === pct) return;
    bars[id] = pct;
    const el = $(id);
    if (el) el.style.width = pct + "%";
  }
  function meter(p) {
    setBar("vadBar", Math.round(p * 100));
    const speech = !!(S.seg && S.seg.active);
    if (bars.speech !== speech) { bars.speech = speech; $("vadBar").classList.toggle("speech", speech); }
    setBar("micBar", Math.min(100, Math.round(Math.sqrt(S.mic ? S.mic.level : 0) * 220)));
    // o miolo do anel acompanha a voz (só enquanto ela ouve um pedido)
    const lvl = S.capture ? Math.round(Math.min(1, bars.micBar / 100) * 20) / 20 : 0;
    if (bars.lvl !== lvl) { bars.lvl = lvl; const o = $("orbe"); if (o) o.style.setProperty("--lvl", lvl); }
  }

  function onSpeechStart(ev) {
    if (S.capture || !S.on) return;
    const now = Date.now();
    const quiet = !S.speaker.speaking && !S.turn && now - S.speakingEndedAt > LIVE_ECHO_MS;
    const open = now < S.armedUntil || (now < S.followUpUntil && !S.speaker.speaking) || (liveOn() && quiet);
    if (open) {
      // já chamaram a Kora, ela perguntou algo ou o modo conversa está ligado: esta fala é o comando
      const conversa = now >= S.armedUntil;   // ninguém disse "Kora": a nuvem descarta silêncio e ruído
      const wakeAudio = now < S.armedUntil ? S.wakeAudio : null;
      const wakeMeta = wakeAudio ? S.wakeMeta : null;
      S.armedUntil = 0; S.followUpUntil = 0; S.wakeAudio = null; S.wakeMeta = null;
      startCapture(ev.start, "", true);
      S.capture.conversa = conversa;
      if (wakeAudio) Object.assign(S.capture, { wakeAudio, wakeMeta, verify: true });
    }
    render();
  }

  function onSpeechEnd(ev) {
    S.lastSeg = { start: ev.start, end: ev.end, at: Date.now() };
    if (S.capture) {
      const c = S.capture;
      if (!c.noWake && !norm(c.hint) && ev.ms < ONLY_WAKE_MS) {
        // disse só "Kora": espera o comando (como a Alexa com o anel aceso). Guarda o "Kora"
        // para ir junto com o comando: assim a nuvem ainda confere que alguém chamou a Kora.
        S.capture = null;
        arm(c.verify ? captureFrames(c.from, ev.end) : null, c.verify ? withFrom(c.wakeMeta, c.from) : null);
        return;
      }
      finish(ev);
    }
  }

  /* ---------------------------------------------------------------- wake word (provisória: Chrome) */
  const SRClass = window.SpeechRecognition || window.webkitSpeechRecognition;
  const Ear = {
    rec: null, running: false, failures: 0, timer: null, session: 0, startedAt: 0,
    start() {
      if (!SRClass || !S.on || S.muted || this.running) return;
      // com o modelo, o Chrome só serve para o texto do comando quando não há transcrição na nuvem,
      // ou como "professor" do aprendizado (confere os disparos e acha os "Kora" que o modelo perdeu)
      if (S.wake && sttMode() !== "navegador" && settings.aprender !== "chrome") return;
      clearTimeout(this.timer);
      const r = new SRClass();
      r.lang = "pt-BR"; r.continuous = true; r.interimResults = true;
      r.onstart = () => { this.running = true; this.session++; };
      r.onresult = (e) => { this.failures = 0; onResults(e, this.session); };
      r.onerror = (e) => {
        if (e.error === "no-speech" || e.error === "aborted") return;
        log("Reconhecimento: " + e.error);
        this.failures++;
      };
      r.onend = () => {
        this.running = false;
        if (Date.now() - this.startedAt < 1000) this.failures++;
        if (S.on && !S.muted) this.timer = setTimeout(() => this.start(), Math.min(150 * 2 ** this.failures, 5000));
      };
      this.rec = r;
      this.startedAt = Date.now();
      try { r.start(); } catch { this.timer = setTimeout(() => this.start(), 1000); }
    },
    stop() {
      clearTimeout(this.timer);
      if (this.rec) { this.rec.onend = this.rec.onresult = this.rec.onerror = null; try { this.rec.abort(); } catch {} }
      this.rec = null; this.running = false;
    },
  };

  function currentReply() {
    return S.turn && S.turn.sentences.length ? S.turn.sentences.join(" ") : S.lastReply;
  }
  function looksLikeEcho(text) {
    const said = currentReply();
    if (!said) return false;
    const reply = new Set(norm(said).split(" "));
    const words = norm(text).split(" ").filter((w) => w.length > 2);
    return !!words.length && words.filter((w) => reply.has(w)).length / words.length >= 0.6;
  }

  function onResults(e, session) {
    for (let k = e.resultIndex; k < e.results.length; k++) {
      const res = e.results[k];
      const text = (res[0].transcript || "").trim();
      if (!text) continue;
      const key = session + ":" + k;
      $("live").textContent = text;
      const c = S.capture;
      if (S.wake) {
        // quem acorda é o modelo; o Chrome só fornece o texto do comando (e ensina, abaixo)
        const echo = looksLikeEcho(text);
        if (c && c.t <= Date.now() + 200 && !echo) {
          const w = KoraWake.detect(text, { sensitivity: "alta" });
          c.hint = w.wake ? w.cmd || c.hint : text;
          c.hintWake = c.hintWake || w.wake;
        }
        if (settings.aprender === "chrome" && !echo) teach(text, key, res.isFinal);
        continue;
      }
      if (c && c.wakeKey === key) { c.hint = KoraWake.detect(text, { sensitivity: "alta" }).cmd || c.hint; continue; }
      if (c && c.noWake && c.t <= Date.now()) {
        if (!looksLikeEcho(text)) c.hint = text;
        continue;
      }
      let w = KoraWake.detect(text, { sensitivity: settings.sensitivity, confidence: res.isFinal ? res[0].confidence : undefined });
      // a própria Kora dizendo "Kora" no alto-falante não pode acordá-la
      if (w.wake && S.speaker.speaking && looksLikeEcho(text)) w = { wake: false };
      if (w.wake) onWake(key, w.cmd, w.word);
      else if (Date.now() < S.armedUntil && res.isFinal && !looksLikeEcho(text) && !S.capture) {
        // armada, mas o VAD não pegou o começo (voz baixa): usa o trecho que tiver
        S.armedUntil = 0;
        startCapture(S.lastSeg ? S.lastSeg.start : Math.max(0, S.mic.index - 60), text, true);
        finish(S.lastSeg && Date.now() - S.lastSeg.at < 1500 ? S.lastSeg : { start: S.capture.from, end: S.mic.index, ms: 0 });
      }
    }
  }

  function onWake(key, cmd, word, meta = null) {
    if (S.capture && S.capture.wakeKey === key) return;
    log(`Ouvi “Kora” (${word}).`);
    beep(880, 90);
    S.speaker.duck(true);
    if (S.turn || S.speaker.speaking) interrupt();     // "Kora, para" / nova pergunta no meio da resposta
    fetch("/api/warm", { method: "POST" }).catch(() => {});
    S.armedUntil = 0; S.followUpUntil = 0;
    const recent = S.lastSeg && Date.now() - S.lastSeg.at < 1500;
    // o modelo acorda no fim do "Kora": garante 2 s de áudio antes desse ponto, mesmo que o VAD
    // tenha começado a fala depois (um "Kora" curto às vezes nem vira fala para o VAD)
    const pre = meta ? Math.max(0, meta.i - Math.round(WAKE_PREROLL_MS / FRAME_MS)) : Infinity;
    if (S.seg.active) {
      startCapture(Math.min(S.seg.start, pre), cmd, false, key, meta); // ainda falando: o VAD termina a captura
    } else if (recent) {
      // o reconhecimento chegou depois do VAD: a fala já terminou
      if (norm(cmd)) { startCapture(S.lastSeg.start, cmd, false, key, meta); finish(S.lastSeg); }
      else if (String(key).startsWith("m")) {
        const from = Math.min(S.lastSeg.start, pre);
        arm(captureFrames(from, S.lastSeg.end), withFrom(meta, from));
      }
      else arm();
    } else {
      // reconheceu sem o VAD ter visto fala (voz muito baixa): grava os últimos 3 s
      startCapture(Math.max(0, S.mic.index - Math.round(3000 / FRAME_MS)), cmd, false, key, meta);
      setTimeout(() => { if (S.capture && S.capture.wakeKey === key && !S.seg.active) finish({ start: S.capture.from, end: S.mic.index, ms: 0 }); }, 800);
    }
    render();
  }

  function startCapture(from, hint, noWake, wakeKey = null, wakeMeta = null) {
    // verify: o áudio começa com "Kora" e a nuvem confere isso antes de responder
    S.capture = { from, hint, noWake, wakeKey, wakeMeta, t: Date.now(), verify: !!(wakeKey && String(wakeKey).startsWith("m")) };
    S.speaker.duck(true);
    render();
  }

  function captureFrames(from, to) {
    return S.mic.ring.filter((f) => f.i >= from && f.i <= to).map((f) => f.data);
  }

  function withFrom(meta, from) {
    return meta ? { ...meta, from } : null;
  }

  function arm(wakeAudio = null, wakeMeta = null) {
    const until = Date.now() + ARM_MS;
    S.armedUntil = until;
    S.wakeAudio = wakeAudio;
    S.wakeMeta = wakeMeta;
    S.speaker.duck(true);
    render();
    setTimeout(() => {
      if (S.armedUntil !== until) return;
      S.armedUntil = 0;
      S.wakeAudio = null;
      S.wakeMeta = null;
      beep(440, 120);                                    // tom baixo: parei de ouvir
      if (!S.turn) S.speaker.duck(false);
      render();
    }, ARM_MS + 50);
  }

  /* ---------------------------------------------------------------- comandos locais (sem nuvem) */
  const STOP_RE = /^(para|pare|parar|chega|silencio|cancela|cancelar|cala a boca|fica quieta|quieta|stop|pode parar|deixa|esquece)$/;
  function localIntent(text) {
    const n = norm(text);
    if (!n) return false;
    if (STOP_RE.test(n)) {
      interrupt(); if (!stopRinging()) midia.parar(); log("Parado por voz.");
      if (liveOn()) stopLive("encerrado por voz");
      return true;
    }
    let m = n.match(/^(?:volume|volume no|volume em|volume para) (\d{1,3})$/);
    if (m) { setVolume(+m[1] <= 10 ? +m[1] / 10 : +m[1] / 100); return true; }
    if (/^(aumenta|sobe|aumentar)( o)? (volume|som)$|^mais alto$/.test(n)) { setVolume(settings.volume + 0.2); return true; }
    if (/^(abaixa|diminui|baixa|abaixar|diminuir)( o)? (volume|som)$|^mais baixo$/.test(n)) { setVolume(settings.volume - 0.2); return true; }
    return false;
  }

  /* ---------------------------------------------------------------- fim da fala: manda para a nuvem */
  function sttMode() {
    if (!S.health || S.health.stt.provider === "navegador") return "navegador";
    return settings.stt === "navegador" ? "navegador" : "servidor";
  }

  async function finish(seg) {
    const c = S.capture;
    if (!c) return;
    S.capture = null;
    const tEnd = performance.now();
    const pad = Math.round(200 / FRAME_MS);
    const kept = S.mic.ring.filter((f) => f.i >= c.from && f.i <= seg.end + pad);
    let frames = kept.map((f) => f.data);
    const learn = wakeInfo(c, kept);
    if (c.wakeAudio) {
      // "Kora" … (pausa) … "que horas são": junta os dois com 0,25 s de silêncio no meio
      const gap = Array.from({ length: Math.round(250 / FRAME_MS) }, () => new Float32Array(frames[0] ? frames[0].length : 512));
      frames = [...c.wakeAudio, ...gap, ...frames];
    }
    render();

    // "Kora, para" resolve aqui mesmo; num disparo do modelo, só se o Chrome também ouviu o "Kora"
    // (senão um falso disparo seguido de "para" calaria a Kora sem a nuvem conferir)
    if ((!c.verify || c.hintWake) && localIntent(c.hint)) { S.speaker.duck(false); render(); return; }

    const mode = sttMode();
    if (mode === "navegador") {
      // sem transcrição na nuvem: espera um pouco o Chrome terminar de entender
      for (let i = 0; i < 12 && !norm(c.hint); i++) await new Promise((r) => setTimeout(r, 100));
      if (!norm(c.hint)) { log("Não entendi o comando."); beep(440, 120); S.speaker.duck(false); render(); return; }
      return send({ text: c.hint, conversa: !!c.conversa }, "/api/kora", c.hint, tEnd);
    }
    if (frames.length < 4) { log("Fala curta demais."); S.speaker.duck(false); render(); return; }
    const wav = encodeWav(frames);
    log(`Áudio: ${(frames.length * FRAME_MS / 1000).toFixed(1)} s, ${Math.round(wav.length / 1024)} KB.`);
    return send({ audio: bytesToB64(wav), hint: c.hint, wake_check: !!c.verify, conversa: !!c.conversa, ...learn },
                "/api/kora/voz", c.hint || "(áudio)", tEnd);
  }

  /* ---------------------------------------------------------------- aprender o "Kora" com o uso */
  // Junto com cada disparo do modelo vai: a nota, em que ponto do áudio ele acordou e se o Chrome
  // também ouviu "Kora". O servidor guarda o trecho com um rótulo automático (kora/aprender.py).
  function wakeInfo(c, kept) {
    if (!c.verify) return {};
    const m = c.wakeMeta;
    const out = { aprender: settings.aprender !== "off" };
    if (!m) return out;
    out.wake_score = Math.round(m.score * 1000) / 1000;
    if (m.threshold != null) out.wake_threshold = Math.round(m.threshold * 1000) / 1000;
    // segundos, no áudio enviado, em que o modelo acordou (o "Kora" sozinho vem na frente, se houver)
    const first = c.wakeAudio ? m.from : kept.length ? kept[0].i : c.from;
    if (m.i >= first) out.wake_at = Math.round(((m.i - first + 1) * FRAME_MS) / 10) / 100;
    if (settings.aprender === "chrome") {
      out.chrome_kora = S.chromeKoraAt >= m.at - 2500 ? true : null;   // o Chrome não ouvir não prova nada
    }
    return out;
  }

  // O Chrome é o "professor": quando ele ouve "Kora" no começo de uma frase e o modelo não
  // acordou, manda esse trecho para o servidor como um acerto que o modelo perdeu.
  const CHROME_KORA = new Set(["kora", "cora", "korra", "corra", "koura", "coura", "korah"]);
  const CHROME_FILLERS = new Set(["ei", "ey", "hey", "oi", "ok", "okay", "e", "ah", "o", "alo", "ola", "psiu", "opa"]);
  function teach(text, key, isFinal) {
    // só conta "Kora" escrito como nome (kora, cora, corra…) logo no começo: "agora", "cara" não
    const words = norm(text).split(" ").filter(Boolean);
    const first = words.find((x, n) => n >= 2 || !CHROME_FILLERS.has(x)) || "";
    if (!CHROME_KORA.has(first)) return;
    S.chromeKoraAt = Date.now();
    if (!isFinal || S.taughtKeys.has(key)) return;
    S.taughtKeys.add(key);
    if (S.taughtKeys.size > 50) S.taughtKeys = new Set([...S.taughtKeys].slice(-20));
    const now = Date.now();
    if (now - S.lastWakeAt < 4000) return;                                 // o modelo acordou: não perdeu
    if (S.capture || S.turn || S.speaker.speaking || now - S.speakingEndedAt < 1500) return;
    if (now < S.armedUntil || now < S.followUpUntil || liveOn()) return;
    const seg = S.seg.active ? null : S.lastSeg;
    if (!seg || now - seg.at > 3000) return;                               // não sei onde está o áudio
    const end = Math.min(seg.end, seg.start + Math.round(2500 / FRAME_MS)); // o "Kora" está no começo
    const kept = S.mic.ring.filter((f) => f.i >= seg.start - Math.round(200 / FRAME_MS) && f.i <= end + 3);
    if (kept.length * FRAME_MS < 400) return;
    // se o modelo chegou ao limiar nesse trecho, ele não perdeu: algo segurou o disparo
    const lv = KoraWakeModel.SENSITIVITY[settings.sensitivity] || KoraWakeModel.SENSITIVITY.media;
    const notas = S.wakeScores.filter((x) => x.i >= seg.start && x.i <= seg.end + 25).map((x) => x.s);
    const max = notas.length ? Math.max(...notas) : 0;
    if (max >= lv.threshold) return;
    const wav = encodeWav(kept.map((f) => f.data));
    fetch("/api/aprender/perdido", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ audio: bytesToB64(wav), texto: text, nota: Math.round(max * 1000) / 1000 }),
    }).then((r) => r.json()).then((j) => {
      if (j.ok) log(`Aprendizado: o Chrome ouviu “${text}” e o modelo não acordou (maior nota ${Math.round(max * 100)}%). Guardei para o treino.`);
    }).catch(() => {});
  }

  async function loadAprendizado() {
    try {
      S.aprendizado = await (await fetch("/api/aprender", { cache: "no-store" })).json();
    } catch { S.aprendizado = null; }
    renderAprendizado();
  }

  function renderAprendizado() {
    const el = $("aprendInfo");
    if (!el) return;
    const a = S.aprendizado;
    if (!a) { el.textContent = "Sem resposta do servidor."; return; }
    if (!a.ligado) { el.textContent = "Desligado no servidor (KORA_APRENDER=off)."; return; }
    const r = a.rotulos || {};
    const u = a.ultimo_treino;
    el.innerHTML = [
      `<b>${a.trechos}</b> trechos guardados neste computador (${a.mb} MB, apagados depois de ${a.dias_guardados} dias):
       ${r.kora || 0} com “Kora”, ${r.provavel || 0} prováveis, ${r.perdido || 0} que o modelo perdeu,
       ${r.nao || 0} falsos disparos, ${r.duvida || 0} na dúvida.`,
      `Modelo em uso: <b>${a.modelo === "aprendido" ? "aprendido com o seu uso" : "original"}</b>.
       ${a.treinando ? "Treinando agora…" : `Treina sozinho a partir das ${a.hora_treino} h, com a caixinha parada.`}`,
      u ? `Último treino (${String(u.quando || "").replace("T", " ").slice(0, 16)}): ${esc(u.resultado || "")}` : "Ainda não treinou.",
    ].map((t) => `<p>${t}</p>`).join("");
  }

  function esc(t) {
    return String(t).replace(/[&<>"]/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[ch]));
  }

  async function aprenderAcao(btn, fn) {
    if (btn.dataset.confirm && btn.dataset.armed !== "1") {
      btn.dataset.armed = "1";
      const label = btn.textContent;
      btn.textContent = btn.dataset.confirm;
      setTimeout(() => { btn.dataset.armed = ""; btn.textContent = label; }, 4000);
      return;
    }
    btn.dataset.armed = "";
    btn.disabled = true;
    try { log(await fn()); } catch (e) { log("Erro: " + e.message); }
    btn.disabled = false;
    loadAprendizado();
  }

  function interrupt() {
    const t = S.turn;
    if (t) {
      t.controller.abort();
      History.add(t.user, t.sentences.length ? t.sentences.join(" ") + " (interrompida)" : "(interrompida antes de responder)");
      S.turn = null;
    }
    if (S.speaker) { S.speaker.stop(); S.speaker.duck(false); }
    render();
  }

  async function send(body, url, label, tEnd) {
    interrupt();
    const turn = { user: label, controller: new AbortController(), sentences: [], tEnd, ms: {}, lastData: Date.now() };
    S.turn = turn;
    const vigia = setInterval(() => {
      if (S.turn !== turn) return clearInterval(vigia);
      if (Date.now() - turn.lastData > TURN_STALL_MS) { turn.parado = true; turn.controller.abort(); }
    }, 2000);
    $("heard").textContent = label;
    $("reply").textContent = "";
    $("lat").textContent = "";
    S.speaker.begin();
    S.speaker.duck(false);
    render();
    let done = null;
    try {
      const res = await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal: turn.controller.signal,
        body: JSON.stringify({ ...body, estado: estado(), history: History.get(), tts: "server", audio_format: "pcm" }),
      });
      if (!res.ok || !res.body) {
        let msg = "HTTP " + res.status;
        try { msg += ": " + (await res.json()).detail; } catch {}
        throw new Error(msg);
      }
      const reader = res.body.getReader();
      const dec = new TextDecoder();
      const leitor = new LeitorNdjson();
      const trata = (ev) => {
        if (S.turn !== turn) return;
        if (ev.t === "heard") {
          turn.user = ev.d || label;
          $("heard").textContent = ev.d || "(nada)";
          log(`Nuvem entendeu (${ev.stt}, ${ev.ms} ms): ${ev.d}`);
        } else if (ev.t === "sent") {
          turn.sentences.push(ev.d);
          $("reply").textContent = turn.sentences.join(" ");
        } else if (ev.t === "audio") {
          const bytes = b64ToBytes(ev.d);
          if (ev.f === "pcm16") S.speaker.pushPcm(bytes, ev.sr); else S.speaker.pushMp3(bytes);
        } else if (ev.t === "say") {
          if (ev.why) log("Voz da nuvem falhou (" + ev.why + "): usando a voz do navegador.");
          S.speaker.speakBrowser(ev.d);
        } else if (ev.t === "nowake") {
          // a nuvem não ouviu "Kora" no começo: foi um falso disparo, fica quieta
          turn.nowake = true;
          $("heard").textContent = "(ignorado)";
          log(`Falso disparo: a nuvem ouviu “${ev.d || "nada"}”, sem “Kora” no começo. Ignorei.`);
          beep(440, 80);
        } else if (ev.t === "acao") {
          applyAction(ev);
        } else if (ev.t === "ignorado") {
          // modo conversa: o que ouviu não era para ela (silêncio, ruído, conversa da sala)
          turn.nowake = true;
          $("heard").textContent = "(ignorado)";
          log(`Modo conversa: ignorei “${ev.d || "silêncio"}”.`);
        } else if (ev.t === "espera") {
          // o servidor ainda está trabalhando (ex.: o Orla fazendo no Mac): só mantém a resposta viva
          if (!turn.esperou) { turn.esperou = true; log("Esperando o servidor (o Orla ainda está fazendo no Mac)…"); }
        } else if (ev.t === "meta") {
          log(`rota: ${ev.route}${ev.tools && ev.tools.length ? " · tools: " + ev.tools.join(", ") : ""}`);
        } else if (ev.t === "tool") {
          log(`tool ${ev.name} (${ev.ms} ms)`);
        } else if (ev.t === "error") {
          log("Erro: " + ev.d);
        } else if (ev.t === "done") {
          done = ev;
        }
      };
      for (;;) {
        const { value, done: end } = await reader.read();
        if (end) break;
        turn.lastData = Date.now();
        leitor.push(dec.decode(value, { stream: true })).forEach(trata);
      }
      leitor.push(dec.decode()).forEach(trata);
      leitor.fim().forEach(trata);
      if (leitor.ruins) log(`Pulei ${leitor.ruins} linha(s) estragada(s) na resposta da nuvem.`);
      if (S.turn === turn) S.speaker.end();
      if (done && S.turn === turn && !turn.nowake) {
        S.lastReply = done.reply;
        History.add(turn.user, done.reply);
        turn.ms = done.ms || {};
        showLatency(turn);
        log("Kora: " + done.reply);
        window.dispatchEvent(new CustomEvent("kora:turno", { detail: { voce: turn.user, kora: done.reply } }));
      }
    } catch (e) {
      if (e.name !== "AbortError") {
        log("Erro: " + e.message);
        if (S.turn === turn) { S.speaker.stop(); S.speaker.speakBrowser("Estou sem conexão com a nuvem."); }
      } else if (turn.parado && S.turn === turn) {
        log(`A resposta parou de chegar por ${TURN_STALL_MS / 1000} s: desisti.`);
        S.speaker.stop();
        S.speaker.speakBrowser("A nuvem demorou demais para responder. Tenta de novo.");
      }
    } finally {
      clearInterval(vigia);
      if (S.turn === turn) S.turn = null;
      render();
    }
  }

  function showLatency(turn) {
    const m = turn.ms;
    const parts = [];
    if (m.stt != null) parts.push(`transcrição ${m.stt} ms`);
    if (m.llm_ttft != null) parts.push(`IA ${m.llm_ttft} ms`);
    if (m.first_audio != null) parts.push(`1º áudio ${m.first_audio} ms`);
    if (turn.audible != null) parts.push(`você ouviu em ${turn.audible} ms`);
    $("lat").textContent = parts.join(" · ");
  }

  function onSpeaking(on) {
    const t = S.turn;
    if (on && t && t.audible == null) {
      t.audible = Math.round(performance.now() - t.tEnd);
      showLatency(t);
    }
    if (!on) {
      S.speakingEndedAt = Date.now();
      const asked = /\?\s*$/.test(S.lastReply);
      // como sempre foi: depois de uma pergunta da Kora, dá para responder sem "Kora" (Ajustes)
      if (!liveOn() && (settings.followUp === "always" || (settings.followUp === "question" && asked))) {
        S.followUpUntil = Date.now() + FOLLOW_UP_MS;
        setTimeout(render, FOLLOW_UP_MS + 50);
      }
      S.speaker.duck(false);
    }
    render();
  }

  /* ---------------------------------------------------------------- modo conversa (live) */
  // "Kora, modo conversa": por até 3 minutos ouve sem o nome. O VAD corta os turnos e a nuvem
  // descarta silêncio, ruído e o que não entender. "Encerra a conversa" ou "para" desliga.
  function liveOn() { return S.liveUntil > 0 && Date.now() < S.liveUntil; }
  function liveLeft() {
    const s = Math.max(0, Math.ceil((S.liveUntil - Date.now()) / 1000));
    return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
  }
  function stopLive(why) {
    if (!S.liveUntil) return;
    S.liveUntil = 0;
    S.liveEnd = false;
    S.liveLivre = false;
    log(`Modo conversa ${why}.`);
    render();
  }
  function liveTick() {
    if (S.liveUntil && Date.now() >= S.liveUntil) {
      S.liveUntil = 0; S.liveEnd = true;
      if (S.liveLivre) S.liveEndLivre = "tempo";
      render();
    }
    // modo livre (Orla): 1 minuto sem pedido, 3 minutos no máximo, Esc no Mac... o servidor desliga e a
    // caixinha para de ouvir sem o nome junto (só com um /api/health que chegou depois de ligar)
    const pc = S.health && S.health.computador;
    if (liveOn() && S.liveLivre && pc && pc.livre === false && S.healthAt > S.liveStart + 1000) {
      S.liveUntil = 0; S.liveEnd = true; S.liveEndLivre = pc.livre_fim || "tempo";
      log("Modo livre desligado no servidor: parei de ouvir sem “Kora”.");
      render();
    }
    const skill = S.health && S.health.skills && S.health.skills.conversa;
    if (liveOn() && skill && !skill.ativa) stopLive("desligado no menu Skills");
    // acabou o tempo: espera ela ficar quieta e avisa numa frase curta
    if (!S.liveEnd || !S.on || !S.speaker) return;
    if (S.capture || S.turn || S.speaker.speaking || S.lembrete || timers.ringing().length) return;
    S.liveEnd = false;
    const livre = S.liveEndLivre;
    S.liveLivre = false;
    S.liveEndLivre = "";
    if (livre) {
      log("Modo livre: acabou, voltei ao normal.");
      send({ livre }, "/api/conversa/fim", "(fim do modo livre)", performance.now());
      return;
    }
    log("Modo conversa: deu 3 minutos, voltei ao normal.");
    send({}, "/api/conversa/fim", "(fim do modo conversa)", performance.now());
  }

  /* ---------------------------------------------------------------- botões físicos */
  function setVolume(v) {
    settings.volume = Math.max(0.05, Math.min(1, Math.round(v * 20) / 20));
    save();
    if (S.speaker) S.speaker.setVolume(settings.volume);
    midia.setVolume(settings.volume);
    $("volLabel").textContent = Math.round(settings.volume * 10);
    document.documentElement.style.setProperty("--vol", settings.volume);
    beep(700, 60);
  }

  function action() {
    if (!S.on) return powerOn();
    if (timers.ringing().length) return stopRinging();
    if (S.turn || S.speaker.speaking) return interrupt();
    if (S.capture) return finish({ start: S.capture.from, end: S.mic.index, ms: 0 });
    beep(880, 90);
    arm();
  }

  function toggleMute() {
    if (!S.on) return;
    S.muted = !S.muted;
    S.mic.setEnabled(!S.muted);
    if (S.muted) { Ear.stop(); S.capture = null; S.armedUntil = 0; S.wakeAudio = null; S.seg.reset(); if (S.wake) S.wake.reset(); }
    else Ear.start();
    $("mute").classList.toggle("on", S.muted);
    render();
  }

  /* ---------------------------------------------------------------- painel */
  async function loadHealth() {
    try {
      S.health = await (await fetch("/api/health")).json();
    } catch { S.health = null; }
    panel();
    loadAprendizado();
  }

  function panel() {
    const h = S.health;
    const rows = [
      ["Wake word", S.wake ? `${S.wake.name}, confirmado pela nuvem`
        : settings.wakeEngine === "modelo" && !S.on ? "modelo “Kora”: carrega ao ligar"
        : SRClass ? "“Kora” pelo reconhecimento do Chrome (reserva)" : "indisponível neste navegador: use o botão de ação"],
      ["Detector de fala", S.vad ? S.vad.name : "carrega ao ligar"],
      ["Eco e ruído", S.mic ? (S.mic.echoCancellation === false ? "eco desligado neste navegador" : "cancelamento do navegador ligado") : "carrega ao ligar"],
      ["Comando enviado como", sttMode() === "servidor" ? "áudio WAV 16 kHz" : "texto do Chrome"],
    ];
    $("device").innerHTML = rows.map(([k, v]) => `<dt>${k}</dt><dd>${v}</dd>`).join("");
    const cloud = h ? [
      ["Transcrição", h.stt.provider === "navegador" ? "sem chave: usa o texto do Chrome" : `${h.stt.provider} (${h.stt.model})`],
      ["IA", h.llm_ready ? h.model : "sem OPENROUTER_API_KEY"],
      ["Voz", h.tts.ready ? `${h.tts.provider} (${h.tts.model})` : `${h.tts.provider}: falta a chave`],
      ["Casa", h.home_assistant ? `Home Assistant, ${h.ha_entities} aparelhos` : "Home Assistant desligado"],
      ["Computador", !h.computador || !h.computador.pareados ? "nenhum Mac vinculado"
        : h.computador.sessao ? "Kora conectada no Mac" : h.computador.online ? "app do Mac aberto" : "app do Mac fechado"],
    ] : [["Servidor", "sem resposta de /api/health"]];
    $("cloud").innerHTML = cloud.map(([k, v]) => `<dt>${k}</dt><dd>${v}</dd>`).join("");
    $("sttSel").disabled = !h || h.stt.provider === "navegador";
  }

  function bindSettings() {
    const bind = (id, key, after) => {
      const el = $(id);
      el.value = settings[key];
      el.onchange = () => { settings[key] = el.value; save(); if (after) after(); };
    };
    bind("sttSel", "stt", panel);
    bind("sensSel", "sensitivity");
    bind("engineSel", "wakeEngine", async () => {
      if (!S.on) return panel();
      Ear.stop();
      S.wake = settings.wakeEngine === "modelo" ? await wakeModel() : null;
      S.wakeQueue = [];
      log(`Wake word: ${S.wake ? S.wake.name : "reconhecimento do Chrome"}.`);
      Ear.start();
      panel();
    });
    bind("endSel", "endSilence", () => S.seg && S.seg.configure({ endSilenceMs: +settings.endSilence }));
    bind("soundSel", "wakeSound");
    bind("followSel", "followUp");
    bind("aprendSel", "aprender", () => { if (S.on) { Ear.stop(); Ear.start(); } });
    $("aprendTreinar").onclick = (e) => aprenderAcao(e.target, async () => {
      const j = await (await fetch("/api/aprender/treinar", { method: "POST" })).json();
      setTimeout(loadAprendizado, 15000);
      return j.ok ? "Aprendizado: treino começou. O resultado aparece nos Ajustes em alguns minutos." : "Aprendizado: já está treinando.";
    });
    $("aprendApagar").onclick = (e) => aprenderAcao(e.target, async () => {
      const j = await (await fetch("/api/aprender", { method: "DELETE" })).json();
      return `Aprendizado: apaguei ${j.apagados} trechos guardados.`;
    });
    $("aprendOriginal").onclick = (e) => aprenderAcao(e.target, async () => {
      const j = await (await fetch("/api/aprender?modelo=true", { method: "DELETE" })).json();
      return `Aprendizado: apaguei ${j.apagados} trechos e voltei ao modelo original.`;
    });
  }

  /* ---------------------------------------------------------------- computador (app do Mac) */
  // O Orla (app do Mac) mostra um código de 6 dígitos; aqui a pessoa digita e vincula. Depois,
  // "Kora, conecta no meu computador" acende o ícone dela na barra de cima do Mac (kora/computador.py).
  async function loadComputador() {
    try {
      const r = await fetch("/api/computador", { cache: "no-store", signal: AbortSignal.timeout(4000) });
      S.computador = r.ok ? await r.json() : null;
    } catch { S.computador = null; }
    renderComputador();
  }

  function renderComputador() {
    const info = $("pcInfo"), lista = $("pcLista");
    if (!info || !lista) return;
    const c = S.computador;
    const card = $("pc"), sub = $("pcSub");
    if (!c) {
      info.textContent = "Sem resposta do servidor."; lista.innerHTML = ""; lista.dataset.html = "";
      if (card) card.dataset.estado = "erro";
      if (sub) sub.textContent = "";
      return;
    }
    const livre = !!(S.health && S.health.computador && S.health.computador.livre);
    info.textContent = !c.pareados ? "Nenhum Mac vinculado"
      : c.sessao && livre ? "Modo livre ligado"
      : c.sessao ? "Conectada ao Mac"
      : c.online ? "Orla aberto no Mac"
      : "Orla fechado no Mac";
    if (sub) sub.textContent = !c.pareados ? "Vincule abaixo para a Kora pedir coisas ao Orla."
      : c.sessao && livre ? "Tudo o que você falar vai para o Orla. Diga “para” para sair."
      : c.sessao ? "Diga “Kora, ativa o modo livre” para pedir coisas no Mac."
      : c.online ? "Diga “Kora, conecta no meu computador”."
      : "Abra o Orla no Mac para conectar.";
    if (card) card.dataset.estado = !c.pareados ? "nenhum" : c.sessao && livre ? "livre" : c.sessao ? "sessao" : c.online ? "aberto" : "fechado";
    const html = c.aparelhos.map((a) => {
      const cls = c.sessao && a.online ? "dot sessao" : a.online ? "dot on" : "dot";
      const estado = c.sessao && a.online ? "conectada" : a.online ? "aberto" : "fechado";
      return `<li><i class="${cls}"></i><span class="nome">${esc(a.nome)} <small>(${estado})</small></span>
        <button data-pc="desvincular" data-id="${esc(a.id)}" data-confirm="Toque de novo" aria-label="Desvincular ${esc(a.nome)}">Desvincular</button></li>`;
    }).join("") + (c.online ? `<li><button data-pc="sessao" data-ativa="${c.sessao ? "" : "1"}">${c.sessao ? "Desconectar" : "Conectar agora"}</button></li>` : "");
    // redesenha só se mudou (roda a cada 3 s: não pode apagar o "Toque de novo" nem o foco)
    if (lista.dataset.html !== html) { lista.innerHTML = html; lista.dataset.html = html; }
  }

  function pcMsg(texto, tipo) {
    const el = $("pcMsg");
    if (!el) return;
    el.textContent = texto || "";
    el.className = tipo || "";
  }

  async function pcPedido(url, opts) {
    const r = await fetch(url, { headers: { "content-type": "application/json" }, ...opts });
    let j = {};
    try { j = await r.json(); } catch { /* sem corpo */ }
    if (!r.ok) throw new Error(j.detail || `erro ${r.status}`);
    return j;
  }

  function bindComputador() {
    const form = $("pcForm");
    if (!form) return;
    form.onsubmit = async (e) => {
      e.preventDefault();
      const input = $("pcCodigo");
      const codigo = input.value.replace(/\D/g, "");
      if (codigo.length !== 6) { pcMsg("O código tem 6 números.", "erro"); return; }
      try {
        const j = await pcPedido("/api/computador/vincular", { method: "POST", body: JSON.stringify({ codigo }) });
        input.value = "";
        pcMsg(`Vinculado: ${j.nome}. Diga “Kora, conecta no meu computador”.`, "ok");
        log(`Computador vinculado: ${j.nome}.`);
      } catch (err) { pcMsg(err.message, "erro"); }
      loadComputador();
    };
    $("pcCodigo").oninput = (e) => {
      const d = e.target.value.replace(/\D/g, "").slice(0, 6);
      e.target.value = d.length > 3 ? `${d.slice(0, 3)} ${d.slice(3)}` : d;
    };
    $("pcLista").onclick = async (e) => {
      const btn = e.target.closest && e.target.closest("button[data-pc]");
      if (!btn) return;
      if (btn.dataset.confirm && btn.dataset.armed !== "1") {
        btn.dataset.armed = "1";
        const label = btn.textContent;
        btn.textContent = btn.dataset.confirm;
        setTimeout(() => { btn.dataset.armed = ""; btn.textContent = label; }, 4000);
        return;
      }
      btn.disabled = true;
      try {
        if (btn.dataset.pc === "desvincular") {
          await pcPedido(`/api/computador/${encodeURIComponent(btn.dataset.id)}`, { method: "DELETE" });
          pcMsg("Mac desvinculado.", "ok");
        } else {
          await pcPedido("/api/computador/sessao", { method: "POST", body: JSON.stringify({ ativa: !!btn.dataset.ativa }) });
          pcMsg("");
        }
      } catch (err) { pcMsg(err.message, "erro"); }
      loadComputador();
    };
  }

  /* ---------------------------------------------------------------- início */
  $("power").onclick = () => (S.wantOn ? powerOff() : powerOn());
  $("action").onclick = action;
  $("mute").onclick = toggleMute;
  $("volUp").onclick = () => setVolume(settings.volume + 0.1);
  $("volDown").onclick = () => setVolume(settings.volume - 0.1);
  $("clearLog").onclick = () => { $("log").textContent = ""; };
  $("timers").onclick = (e) => {
    const id = e.target && e.target.dataset && e.target.dataset.id;
    if (id === "midia") midia.parar();
    else if (id) { timers.cancel([id]); render(); }
  };
  window.addEventListener("keydown", (e) => {
    // em botões, links e campos o espaço é deles (senão o botão focado disparava duas vezes)
    if (e.target.closest && e.target.closest("select,input,textarea,button,a,summary")) return;
    if (e.code === "Space") { e.preventDefault(); action(); }
    if (e.key === "m") toggleMute();
  });
  bindSettings();
  bindComputador();
  $("volLabel").textContent = Math.round(settings.volume * 10);
  document.documentElement.style.setProperty("--vol", settings.volume);
  setInterval(render, 500);
  setInterval(liveTick, 1000);
  setInterval(timerTick, 250);
  render();
  loadHealth();
  powerOn();                       // liga sozinha ao abrir ou recarregar
  setInterval(watchdog, 3000);
  setInterval(loadAprendizado, 60000);
  loadComputador();
  setInterval(loadComputador, 3000);
  window.addEventListener("online", watchdog);
  navigator.mediaDevices && navigator.mediaDevices.addEventListener &&
    navigator.mediaDevices.addEventListener("devicechange", () => setTimeout(watchdog, 500));

  window.KoraDevice = { S, settings, timers, powerOn, powerOff, action, finish, send };   // para depurar no console
})();
