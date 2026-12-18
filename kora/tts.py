"""Voz da Kora na nuvem, em streaming.

Provedores (escolhidos por KORA_TTS_PROVIDER, ou automático pela chave que existir):
  elevenlabs  ElevenLabs (padrão eleven_v4_turbo), HTTP streaming
  cartesia    Cartesia Sonic, HTTP streaming (/tts/bytes)
  edge        edge-tts grátis, só MP3 (reserva quando não há chave)

Formatos pedidos pelo cliente:
  "pcm"  PCM 16 bits mono (KORA_TTS_SAMPLE_RATE): é o que a caixinha toca direto,
         como um alto-falante I2S faria no aparelho físico.
  "mp3"  usado pela página clássica (MediaSource).
edge-tts só gera MP3; nesse caso a caixinha recebe MP3 e toca do mesmo jeito.
"""
from __future__ import annotations

import asyncio
import logging
from collections import OrderedDict
from typing import AsyncIterator

import httpx

from . import config, rede

log = logging.getLogger("kora.tts")

_CACHE: OrderedDict[tuple[str, str, str], bytes] = OrderedDict()
_CACHE_MAX = 64
_CACHEABLE_LEN = 60  # só frases curtas ("Pronto.", "Luz da sala ligada.")

COMMON_PHRASES = ["Pronto.", "Feito.", "Não entendi, pode repetir?", "Desculpe, tive um problema agora."]

PROVIDER = config.TTS
_sem = asyncio.Semaphore(max(1, config.TTS_CONCURRENCY))

# Conexão própria com keep-alive longo: a primeira frase não paga o handshake TLS.
http = rede.cliente(
    timeout=httpx.Timeout(20.0, connect=5.0),
    limits=httpx.Limits(max_keepalive_connections=10, keepalive_expiry=300),
)

ELEVEN_URL = "https://api.elevenlabs.io/v1/text-to-speech/{voice}/stream"
CARTESIA_URL = "https://api.cartesia.ai/tts/bytes"


class TTSError(RuntimeError):
    pass


def output_format(fmt: str) -> dict:
    """Descreve o áudio que stream() vai produzir, para o evento NDJSON."""
    if fmt == "pcm" and PROVIDER in {"elevenlabs", "cartesia"}:
        return {"f": "pcm16", "sr": config.TTS_SAMPLE_RATE}
    return {"f": "mp3"}


def describe() -> dict:
    if PROVIDER == "elevenlabs":
        return {"provider": "elevenlabs", "model": config.ELEVENLABS_MODEL, "voice": config.ELEVENLABS_VOICE_ID,
                "ready": bool(config.ELEVENLABS_API_KEY)}
    if PROVIDER == "cartesia":
        return {"provider": "cartesia", "model": config.CARTESIA_MODEL, "voice": config.CARTESIA_VOICE_ID,
                "ready": bool(config.CARTESIA_API_KEY)}
    return {"provider": "edge", "model": "edge-tts", "voice": config.KORA_VOICE, "ready": True}


def _key_missing() -> str | None:
    if PROVIDER == "elevenlabs" and not config.ELEVENLABS_API_KEY:
        return "ELEVENLABS_API_KEY ausente no .env"
    if PROVIDER == "cartesia" and not config.CARTESIA_API_KEY:
        return "CARTESIA_API_KEY ausente no .env"
    return None


async def _even_chunks(chunks: AsyncIterator[bytes]) -> AsyncIterator[bytes]:
    """PCM 16 bits: nunca corta uma amostra ao meio entre dois pedaços."""
    rest = b""
    async for c in chunks:
        c = rest + c
        cut = len(c) - (len(c) % 2)
        rest = c[cut:]
        if cut:
            yield c[:cut]


async def _http_stream(url: str, **kw) -> AsyncIterator[bytes]:
    async with http.stream("POST", url, **kw) as resp:
        if resp.status_code >= 400:
            err = (await resp.aread()).decode(errors="replace")
            raise TTSError(f"{resp.status_code}: {err[:240]}")
        async for chunk in resp.aiter_bytes():
            if chunk:
                yield chunk


_eleven_no_lang: set[str] = set()


async def _elevenlabs(text: str, fmt: str, previous: str) -> AsyncIterator[bytes]:
    out = f"pcm_{config.TTS_SAMPLE_RATE}" if fmt == "pcm" else "mp3_44100_64"
    body: dict = {
        "text": text,
        "model_id": config.ELEVENLABS_MODEL,
        "voice_settings": {"stability": 0.5, "similarity_boost": 0.75, "speed": config.ELEVENLABS_SPEED},
    }
    if previous:
        body["previous_text"] = previous[-300:]
    if config.ELEVENLABS_MODEL not in _eleven_no_lang:
        body["language_code"] = "pt"
    url = ELEVEN_URL.format(voice=config.ELEVENLABS_VOICE_ID)
    headers = {"xi-api-key": config.ELEVENLABS_API_KEY, "Content-Type": "application/json"}
    try:
        src = _http_stream(url, params={"output_format": out}, headers=headers, json=body)
        async for c in (_even_chunks(src) if fmt == "pcm" else src):
            yield c
    except TTSError as exc:
        # Alguns modelos recusam language_code: tenta de novo sem ele, uma vez.
        msg = str(exc)
        if "language_code" in body and msg.startswith("4") and "language" in msg.lower():
            _eleven_no_lang.add(config.ELEVENLABS_MODEL)
            log.warning("ElevenLabs recusou language_code, repetindo sem: %s", msg)
            async for c in _elevenlabs(text, fmt, previous):
                yield c
            return
        raise TTSError(f"ElevenLabs {msg}") from None


async def _cartesia(text: str, fmt: str) -> AsyncIterator[bytes]:
    if fmt == "pcm":
        out = {"container": "raw", "encoding": "pcm_s16le", "sample_rate": config.TTS_SAMPLE_RATE}
    else:
        out = {"container": "mp3", "sample_rate": 44100, "bit_rate": 64000}
    body = {
        "model_id": config.CARTESIA_MODEL,
        "transcript": text,
        "voice": {"id": config.CARTESIA_VOICE_ID},
        "output_format": out,
        "language": "pt",
        "generation_config": {"speed": config.CARTESIA_SPEED},
    }
    headers = {"Authorization": f"Bearer {config.CARTESIA_API_KEY}", "Cartesia-Version": config.CARTESIA_VERSION}
    try:
        src = _http_stream(CARTESIA_URL, headers=headers, json=body)
        async for c in (_even_chunks(src) if fmt == "pcm" else src):
            yield c
    except TTSError as exc:
        raise TTSError(f"Cartesia {exc}") from None


async def _edge(text: str) -> AsyncIterator[bytes]:
    import edge_tts  # importado só aqui: com ElevenLabs/Cartesia ele nem é usado

    comm = edge_tts.Communicate(text, config.KORA_VOICE, rate=config.KORA_TTS_RATE)
    async for chunk in comm.stream():
        if chunk["type"] == "audio" and chunk["data"]:
            yield chunk["data"]


async def stream(text: str, fmt: str = "mp3", previous: str = "") -> AsyncIterator[bytes]:
    """Gera os pedaços de áudio assim que o provedor manda (formato: output_format(fmt))."""
    fmt = "pcm" if output_format(fmt)["f"] == "pcm16" else "mp3"
    key = (PROVIDER, fmt, text)
    if key in _CACHE:
        _CACHE.move_to_end(key)
        yield _CACHE[key]
        return
    if missing := _key_missing():
        raise TTSError(missing)
    buf = bytearray() if len(text) <= _CACHEABLE_LEN else None
    async with _sem:
        if PROVIDER == "elevenlabs":
            source = _elevenlabs(text, fmt, previous)
        elif PROVIDER == "cartesia":
            source = _cartesia(text, fmt)
        else:
            source = _edge(text)
        async for chunk in source:
            if buf is not None:
                buf += chunk
            yield chunk
    if buf:
        _CACHE[key] = bytes(buf)
        while len(_CACHE) > _CACHE_MAX:
            _CACHE.popitem(last=False)


async def warm() -> None:
    """Abre a conexão TLS com o provedor de voz enquanto a pessoa ainda fala."""
    if PROVIDER == "elevenlabs" and config.ELEVENLABS_API_KEY:
        url, headers = "https://api.elevenlabs.io/v1/models", {"xi-api-key": config.ELEVENLABS_API_KEY}
    elif PROVIDER == "cartesia" and config.CARTESIA_API_KEY:
        url = "https://api.cartesia.ai/voices?limit=1"
        headers = {"Authorization": f"Bearer {config.CARTESIA_API_KEY}", "Cartesia-Version": config.CARTESIA_VERSION}
    else:
        return
    try:
        await http.get(url, headers=headers)
    except httpx.HTTPError:
        pass


async def prewarm() -> None:
    """Frases comuns pré-geradas só no edge-tts (grátis). Nos provedores pagos
    só abre a conexão; frases curtas entram no cache no primeiro uso, sem gastar
    créditos a cada reinício do servidor."""
    if PROVIDER != "edge":
        await warm()
        return
    for phrase in COMMON_PHRASES:
        try:
            async for _ in stream(phrase):
                pass
        except Exception as exc:
            log.warning("tts prewarm failed: %s", exc)
            return
        await asyncio.sleep(0)
