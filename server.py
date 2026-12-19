"""Kora backend ("a nuvem"): FastAPI + OpenRouter (streaming) + voz em streaming.

A caixinha (static/device/) só faz o que um aparelho barato faria: ouvir, detectar
"Kora", cortar a fala com VAD, cancelar eco e tocar o áudio. Todo o resto é aqui.

  POST /api/kora      comando em texto (página clássica, campo de texto)
  POST /api/kora/voz  fala gravada pela caixinha (WAV 16 kHz) -> transcrição na nuvem

Ambos respondem NDJSON enquanto as coisas acontecem, para a voz começar a tocar
enquanto o LLM ainda escreve a segunda frase:

  {"t":"heard","d":"acende a luz","stt":"elevenlabs"}  o que a nuvem entendeu (só /voz)
  {"t":"meta","route":"llm","tools":["ha_servico"]}
  {"t":"sent","d":"Luz da sala acesa."}     texto da frase
  {"t":"audio","f":"pcm16","sr":24000,"d":"<base64>"}  voz (f="mp3" na página clássica/edge-tts)
  {"t":"say","d":"...","why":"..."}         a voz da nuvem falhou: fale isto no navegador
  {"t":"done","reply":"...","ms":{...}}      tempos para medir a latência
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
import time
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Literal

import httpx

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request, Response, WebSocket
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from kora import aprender, computador, config, llm, protecao, router, seguranca, skills, stt, tts
from kora.integrations import homeassistant, mcp_bridge, webhooks
from kora.integrations.homeassistant import ha
from kora.skills import lembretes
from kora.aparelhos import rotas as aparelhos_casa
from kora.registry import registry
from kora.text import SentenceSplitter, clean_for_speech, norm, strip_wake, wake_at_start

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("kora")
seguranca.proteger_log()  # chaves, tokens e códigos de login nunca aparecem no log

FALLBACK_ERROR = "Desculpe, tive um problema agora."
# 19/12: a conta da OpenRouter ficou sem crédito (402) e tudo virava o erro genérico.
SEM_CREDITO = "Estou sem crédito na IA agora. Comandos simples continuam funcionando."
FALLBACK_EMPTY = "Não entendi, pode repetir?"
# Sem chave ou sem internet a Kora não trava: fala uma frase curta e segue (timers, hora… continuam).
SEM_CHAVE = "Para responder isso eu preciso da chave da IA, que ainda não foi configurada."
SEM_INTERNET = "Estou sem internet agora. Tenta de novo daqui a pouco."
MAX_TOOL_ROUNDS = 3


@asynccontextmanager
async def lifespan(_app: FastAPI):
    seguranca.proteger_log()  # de novo: o uvicorn pode ter trocado os handlers depois do import
    router.register_builtin()
    homeassistant.register()
    await skills.iniciar()  # aplica o que foi salvo no menu Skills (ex.: Home Assistant)
    aparelhos_casa.iniciar()  # liga o Matter e o motor de marcas, se já foram usados (em segundo plano)
    webhooks.register()
    await mcp_bridge.start()
    log.info("model=%s fallbacks=%s reasoning=%s tools=%s", config.OPENROUTER_MODEL,
             config.OPENROUTER_FALLBACKS, config.OPENROUTER_REASONING, sorted(registry.tools))
    log.info("voz=%s transcrição=%s", tts.describe(), stt.describe())
    warmers = [asyncio.create_task(c) for c in (llm.warm(), ha.refresh(force=True), tts.prewarm())]
    # Aprender o "Kora" com o uso: limpa trechos velhos e retreina de madrugada (kora/aprender.py)
    warmers.append(asyncio.create_task(aprender.agendador()))
    yield
    for w in warmers:
        w.cancel()
    await mcp_bridge.stop()
    await aparelhos_casa.parar()
    await llm.http.aclose()
    await tts.http.aclose()


# Sem /docs nem /openapi.json: a lista de rotas não fica exposta.
app = FastAPI(title="Kora", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=config.BASE_DIR / "static"), name="static")


class CommandRequest(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    history: list[dict[str, str]] = Field(default_factory=list, max_length=40)
    tts: Literal["server", "browser"] = "server"
    audio_format: Literal["mp3", "pcm"] = "mp3"  # a caixinha pede "pcm"
    # O que está acontecendo na caixinha: timers correndo, se algo está tocando/falando.
    estado: dict[str, Any] = {}
    # True: veio do modo conversa (sem "Kora"); fala vazia ou que não é para ela é ignorada calada.
    conversa: bool = False


class VoiceRequest(BaseModel):
    audio: str = Field(min_length=100, max_length=1_400_000)  # base64 de WAV 16 kHz mono, até ~30 s
    hint: str = Field("", max_length=2000)  # o que o Chrome entendeu (reserva se a transcrição falhar)
    history: list[dict[str, str]] = Field(default_factory=list, max_length=40)
    tts: Literal["server", "browser"] = "server"
    audio_format: Literal["mp3", "pcm"] = "pcm"
    # True quando quem acordou foi o modelo de wake word: a transcrição precisa
    # começar com "Kora", senão foi falso disparo e a caixinha fica quieta.
    wake_check: bool = False
    # Para a caixinha aprender o "Kora" com o uso (só valem com wake_check):
    wake_score: float | None = Field(None, ge=0, le=1)   # nota do modelo quando acordou
    wake_at: float | None = Field(None, ge=0, le=60)     # segundos, no áudio, em que o modelo acordou
    wake_threshold: float | None = Field(None, ge=0, le=1)  # limiar da sensibilidade em uso quando acordou
    chrome_kora: bool | None = None                      # o Chrome (professor) ouviu "Kora"? None = não ouviu
    aprender: bool = True                                # False = não guardar este trecho
    estado: dict[str, Any] = {}
    conversa: bool = False


# ---------------------------------------------------------------- TTS pump
async def tts_pump(sentences: asyncio.Queue, emit, timings: dict[str, float], t0: float, fmt: str = "mp3") -> None:
    """Synthesizes every sentence as soon as it exists (in parallel, up to
    KORA_TTS_CONCURRENCY) and emits the audio strictly in order."""
    order: asyncio.Queue = asyncio.Queue()
    jobs: list[asyncio.Task] = []
    audio_meta = tts.output_format(fmt)

    async def synth(text: str, q: asyncio.Queue, previous: str) -> None:
        try:
            async for chunk in tts.stream(text, fmt, previous):
                q.put_nowait(chunk)
        except Exception as exc:
            log.warning("tts failed: %s", exc)
            q.put_nowait(("fail", text, str(exc)[:240]))
        finally:
            q.put_nowait(None)

    async def feeder() -> None:
        previous = ""
        while (s := await sentences.get()) is not None:
            q: asyncio.Queue = asyncio.Queue()
            jobs.append(asyncio.create_task(synth(s, q, previous)))
            previous = (previous + " " + s).strip()
            order.put_nowait(q)
        order.put_nowait(None)

    feed = asyncio.create_task(feeder())
    try:
        while (q := await order.get()) is not None:
            done = False
            while not done:
                item = await q.get()
                batch = bytearray()
                while True:  # coalesce chunks already waiting
                    if item is None:
                        done = True
                        break
                    if isinstance(item, tuple):
                        emit({"t": "say", "d": item[1], "why": item[2]})
                    else:
                        batch += item
                    if q.empty():
                        break
                    item = q.get_nowait()
                if batch:
                    timings.setdefault("first_audio", round((time.perf_counter() - t0) * 1000))
                    emit({"t": "audio", **audio_meta, "d": base64.b64encode(batch).decode("ascii")})
    finally:
        feed.cancel()
        for j in jobs:
            j.cancel()


# ---------------------------------------------------------------- turn
async def llm_turn(req: CommandRequest, r: router.Route, say, emit, timings, t0) -> str:
    if not config.OPENROUTER_API_KEY:
        raise _SemChave("OPENROUTER_API_KEY ausente no .env")
    # Toda frase da IA passa pelo filtro antes da voz: se vazar modelo, provedor, prompt ou chave,
    # vira uma resposta segura e o resto da resposta é descartado (kora/seguranca.py).
    say = seguranca.Filtro(say)
    long = router.wants_long(req.text)
    timings["long"] = long
    messages = router.build_messages(req.text, req.history, r.context, long)
    max_tokens = config.LLM_MAX_TOKENS_LONG if long else config.LLM_MAX_TOKENS
    tools = list(r.tools)
    web = r.kind == "web"  # o roteador já viu que precisa da web: pesquisa na mesma chamada
    full = ""
    for _ in range(MAX_TOOL_ROUNDS):
        splitter = SentenceSplitter()
        text_acc = ""
        final = None
        if web:
            timings["web"] = True
            emit({"t": "tool", "name": "pesquisar_web", "ms": 0})
        async for d in llm.stream_chat(messages, [] if web else [t.schema() for t in tools], max_tokens, web):
            if d.text:
                text_acc += d.text
                for s in splitter.feed(d.text):
                    say(s)
            else:
                final = d
        for s in splitter.flush():
            say(s)
        full += text_acc
        if final and final.ttft is not None:
            timings.setdefault("llm_ttft", round(final.ttft * 1000))
        if final and final.usage:
            u = final.usage
            timings["tokens_in"] = timings.get("tokens_in", 0) + (u.get("prompt_tokens") or 0)
            timings["tokens_out"] = timings.get("tokens_out", 0) + (u.get("completion_tokens") or 0)
        if web or not final or not final.tool_calls:
            return full
        if any(tc["function"]["name"] == router.WEB_TOOL.name for tc in final.tool_calls):
            # O modelo pediu pesquisa: refaz a mesma pergunta com a web ligada, sem ferramentas.
            log.info("modelo pediu pesquisa na web")
            web = True
            continue

        messages.append({"role": "assistant", "content": text_acc or None, "tool_calls": final.tool_calls})
        spoken: list[str] = []
        all_speak = True

        async def run(tc: dict[str, Any]) -> str:
            nonlocal all_speak
            name = tc["function"]["name"]
            try:
                args = json.loads(tc["function"].get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {}
            ts = time.perf_counter()
            if name == router.META_TOOL.name:
                found, result = router.search_tools(args.get("consulta", ""))
                tools.extend(t for t in found if t not in tools)
                all_speak = False
            else:
                result = await registry.call(name, args)
                tool = registry.get(name)
                if tool and tool.speak_result:
                    spoken.append(result)
                else:
                    all_speak = False
            emit({"t": "tool", "name": name, "ms": round((time.perf_counter() - ts) * 1000)})
            log.info("tool %s (%d argumentos) -> %s", name, len(args), seguranca.fala_log(result))
            return result

        results = await asyncio.gather(*(run(tc) for tc in final.tool_calls))
        for tc, res in zip(final.tool_calls, results):
            # Resultado de ferramenta é dado de fora: entra marcado, nunca como ordem para a IA.
            messages.append({"role": "tool", "tool_call_id": tc["id"],
                             "content": seguranca.dados_externos(tc["function"]["name"], res)})
        if all_speak and spoken:
            reply = " ".join(dict.fromkeys(spoken))  # dedupe identical "Pronto."
            if not text_acc:
                say(reply)
                full += reply
            return full
    say("Pronto.")
    return full or "Pronto."


async def hear(wav: bytes, hint: str, emit, timings: dict[str, float]) -> str:
    """Fala gravada pela caixinha -> texto (na nuvem). Se falhar, usa o texto do Chrome."""
    ts = time.perf_counter()
    source = stt.PROVIDER
    try:
        text = await stt.transcribe(wav)
    except Exception as exc:
        if not hint:
            raise
        log.warning("stt falhou, usando o texto do navegador: %s", exc)
        emit({"t": "error", "d": f"transcrição: {exc}"[:300]})
        text, source = hint, "navegador"
    timings["stt"] = round((time.perf_counter() - ts) * 1000)
    emit({"t": "heard", "d": text, "stt": source, "ms": timings["stt"]})
    return text


async def orchestrate(req: CommandRequest, emit, wav: bytes | None = None, hint: str = "",
                      wake_check: bool = False, guardar=None) -> None:
    t0 = time.perf_counter()
    timings: dict[str, float] = {}
    sentences: asyncio.Queue | None = asyncio.Queue() if req.tts == "server" else None
    pump = asyncio.create_task(tts_pump(sentences, emit, timings, t0, req.audio_format)) if sentences else None
    spoken: list[str] = []
    route_kind = "?"

    def say(text: str) -> None:
        text = clean_for_speech(text)
        if not text:
            return
        spoken.append(text)
        timings.setdefault("first_sentence", round((time.perf_counter() - t0) * 1000))
        emit({"t": "sent", "d": text})
        if sentences:
            sentences.put_nowait(text)

    try:
        if wav is not None:
            heard = await hear(wav, hint, emit, timings)
            if guardar:  # aprender o "Kora": guarda o trecho com o rótulo automático, sem atrasar a resposta
                asyncio.get_running_loop().run_in_executor(None, guardar, heard)
            if wake_check and not wake_at_start(heard, after_trigger=True):
                raise _NoWake(heard)
            # "Kora, acende a luz" -> "acende a luz"; só "Kora" -> pede de novo
            req.text = strip_wake(heard)
            if req.conversa and not para_kora(req.text):
                raise _Ignorado(heard)
            if not req.text:
                route_kind = "vazio"
                raise _Empty()
        elif req.conversa and not para_kora(req.text):
            raise _Ignorado(req.text)
        elif not norm(req.text):   # texto vazio ou só "Kora": pede de novo, como na fala
            route_kind = "vazio"
            raise _Empty()
        r = await router.route(req.text, req.history, req.estado)
        route_kind = r.kind
        emit({"t": "meta", "route": r.kind, "tools": [t.name for t in r.tools]})
        for acao in r.acoes:
            emit({"t": "acao", **acao})
        if r.kind == "local":
            if r.reply:
                say(r.reply)
        else:
            await llm_turn(req, r, say, emit, timings, t0)
        if not spoken and not r.acoes:
            say(FALLBACK_EMPTY)
    except asyncio.CancelledError:
        if pump:
            pump.cancel()
        raise
    except _Empty:
        say(FALLBACK_EMPTY)
    except _Ignorado as ig:
        # Modo conversa: silêncio, ruído ou conversa da sala. Fica quieta.
        route_kind = "ignorado"
        emit({"t": "ignorado", "d": str(ig)})
    except _NoWake as nw:
        # Segunda checagem: o modelo achou que ouviu "Kora", mas a transcrição não começa com o nome.
        route_kind = "sem_kora"
        emit({"t": "nowake", "d": str(nw)})
    except _SemChave as exc:
        emit({"t": "error", "d": str(exc)})
        say(SEM_CHAVE)
    except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
        log.warning("sem internet: %s", type(exc).__name__)
        emit({"t": "error", "d": f"sem internet ({type(exc).__name__})"})
        say(SEM_INTERNET)
    except Exception as exc:
        log.exception("turn failed")
        detalhe = str(exc.detail if isinstance(exc, HTTPException) else exc)
        emit({"t": "error", "d": detalhe[:300]})
        say(SEM_CREDITO if "402" in detalhe and "credit" in detalhe.lower() else FALLBACK_ERROR)
    if sentences:
        sentences.put_nowait(None)
    if pump:
        await pump
    timings["total"] = round((time.perf_counter() - t0) * 1000)
    reply = " ".join(spoken)
    log.info("turn route=%s %s -> %s %s", route_kind, seguranca.fala_log(req.text), seguranca.fala_log(reply), timings)
    emit({"t": "done", "reply": reply, "route": route_kind, "ms": timings})


class _Empty(Exception):
    """A transcrição veio vazia (silêncio, ruído ou só "Kora")."""


class _SemChave(Exception):
    """Falta a chave da IA no .env."""


def modelo_confiante(nota: float | None, limiar: float | None) -> bool:
    """O modelo acordou com folga acima do limiar da sensibilidade: confia nele sem conferir o texto."""
    return aprender.confiante(nota, limiar)   # a mesma regra rotula os trechos guardados


class _NoWake(Exception):
    """O modelo acordou, mas a fala transcrita não começa com "Kora"."""


class _Ignorado(Exception):
    """Modo conversa: o que foi ouvido não parece ser um pedido para a Kora."""


# Modo conversa: o que a transcrição devolve para ruído ou silêncio, e interjeições soltas.
_RUIDO_RE = re.compile(r"^(?:(?:h+m+|a+h+|e+h+|o+h+|u+h+|hum+|aham|uhum|ah+|eh+|oh+|ai+|ui+|tsc|psiu|ha+|rs+|kkk+|"
                       r"\.+|…|\[[^\]]*\]|\([^)]*\)|musica|risos|silencio|obrigad[oa] por assistir\w*|"
                       r"legendas? (?:pela|por) .*|inscreva se.*)\s*)+$")


def para_kora(texto: str) -> bool:
    """No modo conversa a Kora ouve sem o nome. Isto separa um pedido de verdade de silêncio,
    ruído ou "hm". O VAD da caixinha já cortou o resto."""
    from kora.text import norm
    t = norm(texto).strip(" .,!?")
    if len(t) < 2 or _RUIDO_RE.match(t):
        return False
    return True


# 19/12: um pedido para o Orla espera até 45 s sem mandar nada, e a caixinha desiste de uma resposta parada há 45 s
# (TURN_STALL_MS em static/device/firmware.js): ela cortava a espera bem na hora da resposta. Com o servidor quieto,
# vai uma linha {"t":"espera"} a cada ESPERA_VIVO_S para a caixinha saber que ainda está trabalhando.
ESPERA_VIVO_S = 10.0
ESPERA_LINHA = json.dumps({"t": "espera"}) + "\n"


async def _linhas(out: asyncio.Queue) -> AsyncIterator[str]:
    """Os eventos da fila em NDJSON até o None do fim, com a linha de espera quando o servidor fica quieto."""
    while True:
        try:
            ev = await asyncio.wait_for(out.get(), ESPERA_VIVO_S)
        except asyncio.TimeoutError:
            yield ESPERA_LINHA
            continue
        if ev is None:
            return
        yield json.dumps(ev, ensure_ascii=False) + "\n"


async def ndjson(req: CommandRequest, wav: bytes | None = None, hint: str = "",
                 wake_check: bool = False, guardar=None) -> AsyncIterator[str]:
    out: asyncio.Queue = asyncio.Queue()
    task = asyncio.create_task(orchestrate(req, out.put_nowait, wav, hint, wake_check, guardar))
    task.add_done_callback(lambda _t: out.put_nowait(None))
    try:
        async for linha in _linhas(out):
            yield linha
    finally:
        if not task.done():  # browser aborted (barge-in): stop LLM and TTS now
            task.cancel()


class FalaRequest(BaseModel):
    """O que a caixinha manda para ouvir um lembrete: o mesmo formato de áudio dos pedidos."""
    history: list[dict[str, str]] = Field(default_factory=list, max_length=40)
    tts: Literal["server", "browser"] = "server"
    audio_format: Literal["mp3", "pcm"] = "mp3"
    estado: dict[str, Any] = {}


async def falar_so(texto: str, req: FalaRequest, emit, rota: str = "lembrete") -> None:
    """Fala uma frase pronta (lembrete), no mesmo NDJSON dos pedidos, sem passar pelo roteador."""
    t0 = time.perf_counter()
    timings: dict[str, float] = {}
    sentences: asyncio.Queue | None = asyncio.Queue() if req.tts == "server" else None
    pump = asyncio.create_task(tts_pump(sentences, emit, timings, t0, req.audio_format)) if sentences else None
    texto = clean_for_speech(texto)
    try:
        if texto:
            emit({"t": "sent", "d": texto})
            if sentences:
                sentences.put_nowait(texto)
    finally:
        if sentences:
            sentences.put_nowait(None)
        if pump:
            await pump
    timings["total"] = round((time.perf_counter() - t0) * 1000)
    emit({"t": "done", "reply": texto, "route": rota, "ms": timings})


async def ndjson_de(coro_fn) -> AsyncIterator[str]:
    out: asyncio.Queue = asyncio.Queue()
    task = asyncio.create_task(coro_fn(out.put_nowait))
    task.add_done_callback(lambda _t: out.put_nowait(None))
    try:
        async for linha in _linhas(out):
            yield linha
    finally:
        if not task.done():
            task.cancel()


# ---------------------------------------------------------------- routes
@app.get("/")
async def device():
    """A caixinha simulada: o que rodaria no aparelho físico, no navegador."""
    return FileResponse(config.BASE_DIR / "static" / "device" / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/classico")
async def classic():
    """A página antiga (tudo pelo reconhecimento do Chrome), para comparar."""
    return FileResponse(config.BASE_DIR / "static" / "classico.html", headers={"Cache-Control": "no-cache"})


@app.get("/favicon.ico")
async def favicon():
    return Response(status_code=204)


@app.post("/api/kora")
async def kora_command(req: CommandRequest):
    # "Kora, acende a luz" digitado no campo de texto: tira o nome antes de rotear.
    req.text = strip_wake(req.text)
    return StreamingResponse(ndjson(req), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@app.post("/api/kora/voz")
async def kora_voice(req: VoiceRequest):
    """A caixinha manda a fala gravada; a nuvem transcreve, responde e fala."""
    try:
        wav = base64.b64decode(req.audio, validate=True)
        stt.check_wav(wav)
    except (ValueError, stt.STTError) as exc:
        raise HTTPException(400, f"áudio inválido: {exc}") from None
    aprender.atividade()
    use_stt = stt.PROVIDER != "navegador"
    if not use_stt and not req.hint.strip():
        raise HTTPException(400, "sem transcrição no servidor e sem texto do navegador")
    cmd = CommandRequest(text=req.hint.strip() or "…", history=req.history, tts=req.tts, audio_format=req.audio_format,
                         estado=req.estado, conversa=req.conversa)
    if not use_stt:  # só o texto do navegador: mesmo caminho do /api/kora
        cmd.text = strip_wake(cmd.text)
        return StreamingResponse(ndjson(cmd), media_type="application/x-ndjson",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})
    # Como a Alexa: quem decide é o modelo da caixinha. Com nota folgada acima do limiar, a nuvem
    # não confere o "Kora" no texto (a transcrição às vezes come o nome ou escreve "Agora?").
    # Só perto do limiar a transcrição precisa começar com "Kora".
    wake_check = req.wake_check and not modelo_confiante(req.wake_score, req.wake_threshold)
    guardar = None
    if req.wake_check and req.aprender and aprender.ligado():
        def guardar(heard: str) -> None:
            aprender.registrar_disparo(wav, heard, req.wake_score, req.wake_at, req.chrome_kora, req.wake_threshold)
    elif req.aprender and aprender.ligado():
        def guardar(heard: str) -> None:   # pedido sem "Kora" logo depois: a conversa continuou
            if not req.conversa or para_kora(strip_wake(heard)):
                aprender.conversa_seguiu(heard)
    return StreamingResponse(ndjson(cmd, wav, req.hint, wake_check, guardar), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


# ---------------------------------------------------------------- aprender o "Kora" com o uso
class PerdidoRequest(BaseModel):
    audio: str = Field(min_length=100, max_length=200_000)  # WAV 16 kHz mono, até ~6 s
    texto: str = Field(max_length=500)                       # o que o Chrome ouviu ("Kora, que horas são")
    nota: float | None = Field(None, ge=0, le=1)             # a maior nota do modelo nesse trecho


@app.get("/api/aprender")
async def aprender_resumo():
    """Quantos trechos a caixinha guardou, de que tipo, e o que o último retreino decidiu."""
    return await asyncio.to_thread(aprender.resumo)   # lê todos os trechos: fora do laço da caixinha


@app.delete("/api/aprender")
async def aprender_apagar(modelo: bool = False):
    """Apaga todos os trechos guardados. Com ?modelo=true, também esquece o modelo aprendido
    e volta ao original."""
    apagados = await asyncio.to_thread(aprender.apagar_tudo)
    voltou = aprender.voltar_ao_original() if modelo else False
    return {"ok": True, "apagados": apagados, "voltou_ao_original": voltou}


@app.post("/api/aprender/perdido")
async def aprender_perdido(req: PerdidoRequest):
    """O Chrome ouviu "Kora" e o modelo não acordou: guarda como acerto perdido."""
    if not aprender.ligado():
        return {"ok": False, "motivo": "aprendizado desligado (KORA_APRENDER=off)"}
    try:
        wav = base64.b64decode(req.audio, validate=True)
        seconds = stt.check_wav(wav)
    except (ValueError, stt.STTError) as exc:
        raise HTTPException(400, f"áudio inválido: {exc}") from None
    if not 0.3 <= seconds <= 6:
        raise HTTPException(400, "trecho curto ou longo demais")
    meta = await asyncio.to_thread(aprender.registrar_perdido, wav, req.texto, req.nota)
    return {"ok": meta is not None, "id": meta and meta["id"]}


@app.post("/api/aprender/treinar")
async def aprender_treinar():
    """Treina agora (o normal é sozinho, de madrugada). Volta logo; o resultado aparece no resumo."""
    return {"ok": aprender.disparar_treino("pedido na caixinha")}


@app.get("/api/wakeword/kora.onnx")
async def wakeword_modelo():
    """O modelo do "Kora" que a caixinha deve usar: o aprendido com o uso, se já houver, senão o original."""
    return FileResponse(aprender.modelo_servido(), media_type="application/octet-stream",
                        headers={"Cache-Control": "no-cache", "X-Kora-Modelo": aprender.versao_modelo()})


# ---------------------------------------------------------------- gravações para o treino da wake word
GRAVACOES = config.BASE_DIR / "wakeword" / "dados" / "gravacoes"


class GravacaoRequest(BaseModel):
    pessoa: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,31}$")
    tipo: Literal["kora", "outras"]
    audio: str = Field(min_length=100, max_length=400_000)  # WAV 16 kHz mono, até ~10 s


@app.get("/gravar")
async def gravar_page():
    """Página para você e a família gravarem "Kora" e frases comuns (melhora o modelo)."""
    return FileResponse(config.BASE_DIR / "static" / "gravar.html", headers={"Cache-Control": "no-cache"})


@app.get("/api/gravar")
async def gravar_count(pessoa: str = ""):
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,31}", pessoa):
        return {"kora": 0, "outras": 0}
    base = GRAVACOES / pessoa
    return {t: len(list((base / t).glob("*.wav"))) for t in ("kora", "outras")}


@app.post("/api/gravar")
async def gravar_save(req: GravacaoRequest):
    try:
        wav = base64.b64decode(req.audio, validate=True)
        seconds = stt.check_wav(wav)
    except (ValueError, stt.STTError) as exc:
        raise HTTPException(400, f"áudio inválido: {exc}") from None
    if not 0.3 <= seconds <= 10:
        raise HTTPException(400, "gravação curta ou longa demais")
    pasta = GRAVACOES / req.pessoa / req.tipo
    from kora.dados import pasta_privada
    for p in (GRAVACOES.parent, GRAVACOES, GRAVACOES / req.pessoa, pasta):  # vozes da família: só o seu usuário lê
        pasta_privada(p)
    nome = pasta / f"{time.strftime('%Y%m%d-%H%M%S')}-{int(time.perf_counter() * 1000) % 1000:03d}.wav"
    nome.write_bytes(wav)
    return {"ok": True, "total": len(list(pasta.glob("*.wav")))}


@app.post("/api/lembretes/{lembrete_id}/tocar")
async def lembrete_tocar(lembrete_id: str, req: FalaRequest):
    """A caixinha viu um lembrete vencido no /api/health: tira da lista e fala. Se já foi
    entregue (duas abas abertas, por exemplo), não fala nada."""
    item = lembretes.entregar(lembrete_id)
    texto = lembretes.frase_entrega(item) if item else ""
    if item:
        log.info("lembrete entregue: %s", seguranca.fala_log(item["texto"]))
    return StreamingResponse(ndjson_de(lambda emit: falar_so(texto, req, emit)), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@app.post("/api/aviso/{aviso_id}/falar")
async def aviso_falar(aviso_id: str, req: FalaRequest):
    """A caixinha viu no /api/health (computador.avisos) a resposta de um pedido que o Orla terminou depois dos
    45 s: tira da lista e fala. Fora de /api/computador de propósito (aquele caminho é só localhost, e a caixinha
    pode estar na rede com KORA_HOSTS)."""
    from kora.skills import computador as pc
    texto = computador.hub.entregar_aviso(aviso_id[:40])
    frase = pc.terminou(texto) if texto else ""
    return StreamingResponse(ndjson_de(lambda emit: falar_so(frase, req, emit, "computador")),
                             media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


class ConversaFimRequest(FalaRequest):
    livre: str = Field("", max_length=20)   # o modo conversa veio do modo livre: por que ele acabou


@app.post("/api/conversa/fim")
async def conversa_fim(req: ConversaFimRequest):
    """A caixinha avisa que os 3 minutos do modo conversa acabaram (ou o modo livre do Orla): a Kora fala
    uma frase curta. No modo livre, também desliga no servidor se ainda estiver ligado."""
    from kora.skills import computador as pc, conversa
    frase = conversa.FIM_TEMPO
    if req.livre:
        if computador.hub.livre:
            await computador.hub.definir_livre(False, "tempo")
        frase = pc.fim_livre(req.livre)
    return StreamingResponse(ndjson_de(lambda emit: falar_so(frase, req, emit, "conversa")),
                             media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@app.post("/api/warm")
async def warm(bg: BackgroundTasks):
    """Called by the browser when it hears the wake word, before the command ends."""
    bg.add_task(llm.warm)
    bg.add_task(tts.warm)
    bg.add_task(ha.refresh)
    return {"ok": True}


@app.get("/api/health")
async def health():
    return {
        "model": config.OPENROUTER_MODEL,
        "reasoning": config.OPENROUTER_REASONING,
        "voice": config.KORA_VOICE if tts.PROVIDER == "edge" else tts.describe()["voice"],
        "tts": tts.describe(),
        "stt": stt.describe(),
        "llm_ready": bool(config.OPENROUTER_API_KEY),
        "home_assistant": ha.enabled and skills.ativa("casa"),
        "skills": {"ativas": [s.id for s in skills.REGISTRO if s.ativa()],
                   "conversa": skills.get("conversa").para_caixinha()},
        "ha_entities": len(ha.entities),
        # lembretes que já deram a hora: a caixinha toca e pede /api/lembretes/{id}/tocar
        "lembretes": lembretes.vencidos() if skills.ativa("lembretes") else [],
        "tools": {name: t.group for name, t in registry.tools.items()},
        "aprender": aprender.ligado(),
        "wakeword": {"versao": aprender.versao_modelo(), "aprendido": aprender.modelo_servido() != aprender.MODELO_BASE},
        # app do Mac (o Orla): quantos pareados, quantos abertos agora e se a sessão está ligada
        "computador": {k: v for k, v in computador.hub.resumo().items() if k != "aparelhos"},
    }


# ---------------------------------------------------------------- menu Skills (como o app da Alexa)
_HOSTS_LOCAIS = {"localhost", "127.0.0.1", "::1"}


def _e_local(netloc: str) -> bool:
    host = netloc.strip().lower()
    if host.startswith("["):
        host = host[1:].split("]", 1)[0]
    else:
        host = host.rsplit(":", 1)[0] if host.count(":") == 1 else host
    return host in _HOSTS_LOCAIS


class GuardaSkills:
    """O menu Skills mexe em contas e tokens: só responde a quem está neste computador, e
    recusa pedidos vindos de outros sites (o navegador manda o Origin deles).
    Middleware ASGI puro, para não atrapalhar o streaming das respostas."""

    def __init__(self, app_) -> None:
        self.app = app_

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"].startswith(("/api/skills", "/skills", "/oauth/", "/api/aparelhos", "/api/computador")):
            from urllib.parse import urlsplit
            headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
            origin = headers.get("origin", "")
            if not _e_local(headers.get("host", "")) or (origin and not _e_local(urlsplit(origin).netloc)):
                resp = JSONResponse({"detail": "isto só abre neste computador (localhost)"}, status_code=403)
                await resp(scope, receive, send)
                return
        await self.app(scope, receive, send)


app.add_middleware(GuardaSkills)
# Por fora de tudo: só localhost (ou KORA_HOSTS), nada de outros sites, limite de tamanho e de
# pedidos, cabeçalhos contra clickjacking (kora/protecao.py).
app.add_middleware(protecao.Guarda)
limite = protecao.limite


def _base_local(request: Request) -> str:
    """Endereço de volta do login (OAuth). O Spotify só aceita 127.0.0.1, não "localhost"."""
    return f"http://127.0.0.1:{request.url.port or 80}"


def _skill_ou_404(skill_id: str) -> skills.Skill:
    s = skills.get(skill_id)
    if not s:
        raise HTTPException(404, "skill não existe")
    return s


class SkillUpdate(BaseModel):
    ativa: bool | None = None
    ajustes: dict[str, Any] | None = None


@app.get("/skills")
async def skills_page():
    return FileResponse(config.BASE_DIR / "static" / "skills.html", headers={"Cache-Control": "no-cache"})


@app.get("/api/skills")
async def skills_lista():
    return {"skills": [s.para_menu() for s in skills.REGISTRO]}


@app.post("/api/skills/{skill_id}")
async def skills_mudar(skill_id: str, req: SkillUpdate):
    s = _skill_ou_404(skill_id)
    if req.ativa is not None:
        skills.ligar(s.id, req.ativa)
    if req.ajustes:
        skills.guardar_ajustes(s, req.ajustes)
        try:
            await s.ao_mudar()
        except Exception as exc:
            log.exception("skill %s: ao_mudar", s.id)
            raise HTTPException(400, f"não deu para aplicar: {exc}") from None
    return s.para_menu()


@app.post("/api/skills/{skill_id}/conectar")
async def skills_conectar(skill_id: str, request: Request):
    s = _skill_ou_404(skill_id)
    try:
        extra = await request.json() if await request.body() else {}
    except ValueError:
        extra = {}
    try:
        url = await s.conectar(_base_local(request), extra if isinstance(extra, dict) else {})
    except Exception as exc:
        raise HTTPException(400, str(exc)) from None
    if s.conta == "aparelho":   # aparelho da rede (ar Gree): não tem login, volta o cartão já atualizado
        return {"mensagem": url, "skill": s.para_menu()}
    return {"url": url}


@app.post("/api/skills/{skill_id}/desconectar")
async def skills_desconectar(skill_id: str):
    s = _skill_ou_404(skill_id)
    await s.desconectar()
    return s.para_menu()


@app.get("/oauth/{skill_id}/callback")
async def oauth_volta(skill_id: str, request: Request, code: str = "", state: str = "", error: str = ""):
    """Volta do login (Spotify, Google, Home Assistant): troca o código pelo token, guarda só neste
    computador e devolve a pessoa para o menu Skills, já conectada (ou com o motivo do erro)."""
    s = _skill_ou_404(skill_id)
    if error or not code:
        q = {"erro": "Login cancelado."}
    else:
        try:
            import inspect
            extra = {"params": dict(request.query_params)} if "params" in inspect.signature(s.callback).parameters else {}
            await s.callback(code, state, _base_local(request), **extra)
            q = {"ok": s.id}
        except Exception as exc:
            log.warning("oauth %s: %s", skill_id, exc)
            q = {"erro": f"Não deu para conectar: {exc}"}
    from urllib.parse import urlencode
    return RedirectResponse(f"/skills?{urlencode(q)}#{s.id}", status_code=303)


# Aparelhos da casa (Matter, conta Tuya, marcas pelo motor, Buscar dispositivos): kora/aparelhos/rotas.py
app.include_router(aparelhos_casa.rotas)


# ---------------------------------------------------------------- app do Mac (Orla, kora/computador.py)
@app.websocket("/ws/computador")
async def computador_ws(ws: WebSocket):
    """O app do Mac fica ligado aqui. Os middlewares HTTP não veem WebSocket, então a mesma regra
    de endereço vai aqui: só localhost (ou KORA_HOSTS) e nada de página de outro site."""
    from urllib.parse import urlsplit
    host = ws.headers.get("host", "")
    origin = ws.headers.get("origin", "")
    if not protecao.host_permitido(host) or (origin and (origin == "null" or not protecao.host_permitido(urlsplit(origin).netloc))):
        await ws.close(code=1008)
        return
    await ws.accept()
    await computador.hub.atender(ws)


class VincularRequest(BaseModel):
    codigo: str = Field(min_length=1, max_length=20)


class SessaoRequest(BaseModel):
    ativa: bool


@app.get("/api/computador")
async def computador_estado():
    return computador.hub.resumo()


@app.post("/api/computador/vincular")
async def computador_vincular(req: VincularRequest):
    try:
        return await computador.hub.vincular(req.codigo)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@app.post("/api/computador/sessao")
async def computador_sessao(req: SessaoRequest):
    hub = computador.hub
    if req.ativa and not hub.online():
        raise HTTPException(409, "o Orla não está aberto em nenhum Mac pareado")
    await hub.definir_sessao(req.ativa, "site")
    return hub.resumo()


@app.delete("/api/computador/{aparelho}")
async def computador_desvincular(aparelho: str):
    if not await computador.hub.desvincular(aparelho):
        raise HTTPException(404, "computador não encontrado")
    return computador.hub.resumo()
