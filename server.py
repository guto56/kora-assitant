"""Kora backend: FastAPI + OpenRouter (streaming) + edge-tts (streaming).

/api/kora answers with NDJSON events as they happen, so the browser starts
speaking the first sentence while the LLM is still writing the second:

  {"t":"meta","route":"llm","tools":["ha_servico"]}
  {"t":"sent","d":"Luz da sala acesa."}     sentence text (browser TTS speaks it)
  {"t":"audio","d":"<base64 mp3>"}           server TTS chunks (only if tts=server)
  {"t":"say","d":"..."}                      server TTS failed: speak this in the browser
  {"t":"done","reply":"...","ms":{...}}      timings for latency debugging
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import time
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Literal

from fastapi import BackgroundTasks, FastAPI, HTTPException, Response
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from kora import config, llm, router, tts
from kora.integrations import homeassistant, mcp_bridge, webhooks
from kora.integrations.homeassistant import ha
from kora.registry import registry
from kora.text import SentenceSplitter, clean_for_speech, strip_wake

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("kora")

FALLBACK_ERROR = "Desculpe, tive um problema agora."
FALLBACK_EMPTY = "Não entendi, pode repetir?"
MAX_TOOL_ROUNDS = 3


@asynccontextmanager
async def lifespan(_app: FastAPI):
    router.register_builtin()
    homeassistant.register()
    webhooks.register()
    await mcp_bridge.start()
    log.info("model=%s fallbacks=%s reasoning=%s tools=%s", config.OPENROUTER_MODEL,
             config.OPENROUTER_FALLBACKS, config.OPENROUTER_REASONING, sorted(registry.tools))
    warmers = [asyncio.create_task(c) for c in (llm.warm(), ha.refresh(force=True), tts.prewarm())]
    yield
    for w in warmers:
        w.cancel()
    await mcp_bridge.stop()
    await llm.http.aclose()


app = FastAPI(title="Kora", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=config.BASE_DIR / "static"), name="static")


class CommandRequest(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    history: list[dict[str, str]] = []
    tts: Literal["server", "browser"] = "server"


# ---------------------------------------------------------------- TTS pump
async def tts_pump(sentences: asyncio.Queue, emit, timings: dict[str, float], t0: float) -> None:
    """Synthesizes every sentence as soon as it exists (in parallel) and emits
    the audio strictly in order."""
    order: asyncio.Queue = asyncio.Queue()
    jobs: list[asyncio.Task] = []

    async def synth(text: str, q: asyncio.Queue) -> None:
        try:
            async for chunk in tts.stream(text):
                q.put_nowait(chunk)
        except Exception as exc:
            log.warning("tts failed: %s", exc)
            q.put_nowait(("fail", text))
        finally:
            q.put_nowait(None)

    async def feeder() -> None:
        while (s := await sentences.get()) is not None:
            q: asyncio.Queue = asyncio.Queue()
            jobs.append(asyncio.create_task(synth(s, q)))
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
                        emit({"t": "say", "d": item[1]})
                    else:
                        batch += item
                    if q.empty():
                        break
                    item = q.get_nowait()
                if batch:
                    timings.setdefault("first_audio", round((time.perf_counter() - t0) * 1000))
                    emit({"t": "audio", "d": base64.b64encode(batch).decode("ascii")})
    finally:
        feed.cancel()
        for j in jobs:
            j.cancel()


# ---------------------------------------------------------------- turn
async def llm_turn(req: CommandRequest, r: router.Route, say, emit, timings, t0) -> str:
    if not config.OPENROUTER_API_KEY:
        raise HTTPException(400, "OPENROUTER_API_KEY ausente no .env")
    messages = router.build_messages(req.text, req.history, r.context)
    tools = list(r.tools)
    full = ""
    for _ in range(MAX_TOOL_ROUNDS):
        splitter = SentenceSplitter()
        text_acc = ""
        final = None
        async for d in llm.stream_chat(messages, [t.schema() for t in tools]):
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
        if not final or not final.tool_calls:
            return full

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
            log.info("tool %s %s -> %s", name, args, result[:120])
            return result

        results = await asyncio.gather(*(run(tc) for tc in final.tool_calls))
        for tc, res in zip(final.tool_calls, results):
            messages.append({"role": "tool", "tool_call_id": tc["id"], "content": res})
        if all_speak and spoken:
            reply = " ".join(dict.fromkeys(spoken))  # dedupe identical "Pronto."
            if not text_acc:
                say(reply)
                full += reply
            return full
    say("Pronto.")
    return full or "Pronto."


async def orchestrate(req: CommandRequest, emit) -> None:
    t0 = time.perf_counter()
    timings: dict[str, float] = {}
    sentences: asyncio.Queue | None = asyncio.Queue() if req.tts == "server" else None
    pump = asyncio.create_task(tts_pump(sentences, emit, timings, t0)) if sentences else None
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
        r = await router.route(req.text, req.history)
        route_kind = r.kind
        emit({"t": "meta", "route": r.kind, "tools": [t.name for t in r.tools]})
        if r.reply:
            say(r.reply)
        else:
            await llm_turn(req, r, say, emit, timings, t0)
        if not spoken:
            say(FALLBACK_EMPTY)
    except asyncio.CancelledError:
        if pump:
            pump.cancel()
        raise
    except Exception as exc:
        log.exception("turn failed")
        emit({"t": "error", "d": str(exc.detail if isinstance(exc, HTTPException) else exc)[:300]})
        say(FALLBACK_ERROR)
    if sentences:
        sentences.put_nowait(None)
    if pump:
        await pump
    timings["total"] = round((time.perf_counter() - t0) * 1000)
    reply = " ".join(spoken)
    log.info("turn route=%s %r -> %r %s", route_kind, req.text, reply[:80], timings)
    emit({"t": "done", "reply": reply, "route": route_kind, "ms": timings})


async def ndjson(req: CommandRequest) -> AsyncIterator[str]:
    out: asyncio.Queue = asyncio.Queue()
    task = asyncio.create_task(orchestrate(req, out.put_nowait))
    task.add_done_callback(lambda _t: out.put_nowait(None))
    try:
        while (ev := await out.get()) is not None:
            yield json.dumps(ev, ensure_ascii=False) + "\n"
    finally:
        if not task.done():  # browser aborted (barge-in): stop LLM and TTS now
            task.cancel()


# ---------------------------------------------------------------- routes
@app.get("/")
async def index():
    return FileResponse(config.BASE_DIR / "static" / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/favicon.ico")
async def favicon():
    return Response(status_code=204)


@app.post("/api/kora")
async def kora_command(req: CommandRequest):
    # "Kora, acende a luz" digitado no campo de texto: tira o nome antes de rotear.
    req.text = strip_wake(req.text) or req.text
    return StreamingResponse(ndjson(req), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@app.post("/api/warm")
async def warm(bg: BackgroundTasks):
    """Called by the browser when it hears the wake word, before the command ends."""
    bg.add_task(llm.warm)
    bg.add_task(ha.refresh)
    return {"ok": True}


@app.get("/api/health")
async def health():
    return {
        "model": config.OPENROUTER_MODEL,
        "reasoning": config.OPENROUTER_REASONING,
        "voice": config.KORA_VOICE,
        "home_assistant": ha.enabled,
        "ha_entities": len(ha.entities),
        "tools": {name: t.group for name, t in registry.tools.items()},
    }
