"""edge-tts streaming with a small cache for short, repeated phrases."""
from __future__ import annotations

import asyncio
import logging
from collections import OrderedDict
from typing import AsyncIterator

import edge_tts

from . import config

log = logging.getLogger("kora.tts")

_CACHE: OrderedDict[str, bytes] = OrderedDict()
_CACHE_MAX = 64
_CACHEABLE_LEN = 60  # only short phrases ("Pronto.", "Luz da sala ligada.")

COMMON_PHRASES = ["Pronto.", "Feito.", "Não entendi, pode repetir?", "Desculpe, tive um problema agora."]


async def stream(text: str) -> AsyncIterator[bytes]:
    """Yields MP3 chunks as soon as edge-tts produces them."""
    if text in _CACHE:
        _CACHE.move_to_end(text)
        yield _CACHE[text]
        return
    buf = bytearray() if len(text) <= _CACHEABLE_LEN else None
    comm = edge_tts.Communicate(text, config.KORA_VOICE, rate=config.KORA_TTS_RATE)
    async for chunk in comm.stream():
        if chunk["type"] == "audio" and chunk["data"]:
            if buf is not None:
                buf += chunk["data"]
            yield chunk["data"]
    if buf:
        _CACHE[text] = bytes(buf)
        while len(_CACHE) > _CACHE_MAX:
            _CACHE.popitem(last=False)


async def prewarm() -> None:
    for phrase in COMMON_PHRASES:
        try:
            async for _ in stream(phrase):
                pass
        except Exception as exc:
            log.warning("tts prewarm failed: %s", exc)
            return
        await asyncio.sleep(0)
