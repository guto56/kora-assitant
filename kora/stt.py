"""Transcrição na nuvem da fala que a caixinha gravou.

A caixinha só grava (depois da palavra de ativação, cortada pelo VAD) e manda um
WAV de 16 kHz mono. Aqui ele vira texto:
  elevenlabs  ElevenLabs Scribe   (POST /v1/speech-to-text)
  cartesia    Cartesia ink-whisper (POST /stt)
  navegador   sem transcrição no servidor: usa o texto que o Chrome já reconheceu
"""
from __future__ import annotations

import io
import logging
import wave

from .seguranca import fala_log
from . import config, tts  # tts.http: mesma conexão keep-alive da voz (mesmo host)

log = logging.getLogger("kora.stt")

PROVIDER = config.STT
MAX_SECONDS = 30


class STTError(RuntimeError):
    pass


def describe() -> dict:
    if PROVIDER == "elevenlabs":
        return {"provider": "elevenlabs", "model": config.ELEVENLABS_STT_MODEL}
    if PROVIDER == "cartesia":
        return {"provider": "cartesia", "model": "ink-whisper"}
    return {"provider": "navegador", "model": "reconhecimento do Chrome"}


def check_wav(data: bytes) -> float:
    """Confere que é um WAV PCM 16 bits mono e devolve a duração em segundos."""
    try:
        with wave.open(io.BytesIO(data)) as w:
            if w.getsampwidth() != 2 or w.getnchannels() != 1:
                raise STTError("áudio precisa ser PCM 16 bits mono")
            if not 4000 <= w.getframerate() <= 96000:
                raise STTError(f"taxa de amostragem estranha ({w.getframerate()} Hz)")
            seconds = w.getnframes() / float(w.getframerate())
    except (wave.Error, EOFError) as exc:
        raise STTError(f"WAV inválido: {exc}") from None
    if seconds > MAX_SECONDS:
        raise STTError(f"áudio longo demais ({seconds:.1f} s)")
    return seconds


async def transcribe(wav: bytes) -> str:
    if PROVIDER == "elevenlabs":
        resp = await tts.http.post(
            "https://api.elevenlabs.io/v1/speech-to-text",
            headers={"xi-api-key": config.ELEVENLABS_API_KEY},
            data={"model_id": config.ELEVENLABS_STT_MODEL, "language_code": "pt", "tag_audio_events": "false"},
            files={"file": ("fala.wav", wav, "audio/wav")},
        )
        name = "ElevenLabs"
    elif PROVIDER == "cartesia":
        resp = await tts.http.post(
            "https://api.cartesia.ai/stt",
            headers={"Authorization": f"Bearer {config.CARTESIA_API_KEY}", "Cartesia-Version": config.CARTESIA_VERSION},
            data={"model": "ink-whisper", "language": "pt"},
            files={"file": ("fala.wav", wav, "audio/wav")},
        )
        name = "Cartesia"
    else:
        raise STTError("sem transcrição no servidor (KORA_STT_PROVIDER=navegador)")
    if resp.status_code >= 400:
        raise STTError(f"{name} {resp.status_code}: {resp.text[:240]}")
    text = (resp.json().get("text") or "").strip()
    log.info("stt %s -> %s", name, fala_log(text))
    return text
