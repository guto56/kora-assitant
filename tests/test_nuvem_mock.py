"""Testa o caminho da nuvem sem chaves reais e sem internet.

Finge ser a ElevenLabs e a Cartesia (httpx.MockTransport) e confere:
  - o pedido de transcrição e o de voz saem no formato certo
  - /api/kora/voz devolve "heard", a resposta e áudio PCM 16 bits 24 kHz
  - /api/kora com audio_format=mp3 pede MP3

Rodar:  python tests/test_nuvem_mock.py
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
os.environ.setdefault("KORA_DADOS", __import__("tempfile").mkdtemp(prefix="kora-teste-"))  # não mexe nos seus ajustes
WAV = (ROOT / "tests" / "fixtures" / "fala-kora.wav").read_bytes()
# A resposta de "que horas são" muda com o relógio: "Agora são 19:02.", "São 23 horas.", "É meio-dia."…
HORA_FALADA = __import__("re").compile(r"^(Agora (são|é) |São \d+ horas\.|É (uma hora|meia-noite|meio-dia)\.)")


def check(provider: str) -> None:
    import httpx

    sys.path.insert(0, str(ROOT))
    import server  # noqa: E402
    from kora import config, stt, tts  # noqa: E402

    assert tts.PROVIDER == provider and stt.PROVIDER == provider, (tts.PROVIDER, stt.PROVIDER)
    seen: list[httpx.Request] = []
    transcript = {"text": "Kora, que horas são?"}

    def fake(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        url = str(request.url)
        if "speech-to-text" in url or url.endswith("/stt"):
            assert b"fala.wav" in request.content
            return httpx.Response(200, json=dict(transcript))
        if "text-to-speech" in url or "tts/bytes" in url:
            body = json.loads(request.content)
            pcm = "pcm" in request.url.params.get("output_format", "") or body.get("output_format", {}).get("container") == "raw"
            return httpx.Response(200, content=(b"\x01\x00" * 2400) if pcm else b"ID3fakemp3")
        return httpx.Response(200, json={})

    tts.http = httpx.AsyncClient(transport=httpx.MockTransport(fake))

    async def run() -> None:
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url="http://localhost")
        body = {"audio": base64.b64encode(WAV).decode(), "hint": "", "audio_format": "pcm"}
        r = await client.post("/api/kora/voz", json=body)
        assert r.status_code == 200, r.text
        events = [json.loads(line) for line in r.text.splitlines() if line.strip()]
        kinds = [e["t"] for e in events]
        heard = next(e for e in events if e["t"] == "heard")
        assert heard["d"] == "Kora, que horas são?" and heard["stt"] == provider, heard
        audio = [e for e in events if e["t"] == "audio"]
        assert audio and audio[0]["f"] == "pcm16" and audio[0]["sr"] == config.TTS_SAMPLE_RATE, audio[:1]
        assert sum(len(base64.b64decode(e["d"])) for e in audio) % 2 == 0
        assert kinds[-1] == "done", kinds

        tts_req = next(q for q in seen if "text-to-speech" in str(q.url) or "tts/bytes" in str(q.url))
        payload = json.loads(tts_req.content)
        if provider == "elevenlabs":
            assert tts_req.headers["xi-api-key"] == "chave-falsa"
            assert tts_req.url.params["output_format"] == f"pcm_{config.TTS_SAMPLE_RATE}"
            assert payload["model_id"] == config.ELEVENLABS_MODEL and HORA_FALADA.match(payload["text"])
        else:
            assert tts_req.headers["authorization"] == "Bearer chave-falsa"
            assert payload["output_format"] == {"container": "raw", "encoding": "pcm_s16le", "sample_rate": config.TTS_SAMPLE_RATE}
            assert payload["voice"] == {"mode": "id", "id": config.CARTESIA_VOICE_ID} or payload["voice"].get("id") == config.CARTESIA_VOICE_ID

        r = await client.post("/api/kora", json={"text": "que horas são", "audio_format": "mp3"})
        audio = [json.loads(x) for x in r.text.splitlines() if '"audio"' in x]
        assert audio and audio[0]["f"] == "mp3", audio[:1]

        r = await client.post("/api/kora/voz", json={"audio": base64.b64encode(b"x" * 300).decode()})
        assert r.status_code == 400

        # segunda checagem do nome: com "Kora" na frente responde; sem, fica quieta
        body["wake_check"] = True
        r = await client.post("/api/kora/voz", json=body)
        kinds = [json.loads(x)["t"] for x in r.text.splitlines() if x.strip()]
        assert "nowake" not in kinds and "audio" in kinds, kinds
        transcript["text"] = "a hora que a gente chegar lá"
        n_tts = len([q for q in seen if "text-to-speech" in str(q.url) or "tts/bytes" in str(q.url)])
        r = await client.post("/api/kora/voz", json=body)
        events = [json.loads(x) for x in r.text.splitlines() if x.strip()]
        kinds = [e["t"] for e in events]
        assert "nowake" in kinds and "audio" not in kinds and "sent" not in kinds, kinds
        assert events[-1]["t"] == "done" and events[-1]["reply"] == "", events[-1]
        assert n_tts == len([q for q in seen if "text-to-speech" in str(q.url) or "tts/bytes" in str(q.url)])
        # a nuvem às vezes escreve o "Kora" de verdade como "Agora?" (log do teste de 18/12): responde
        transcript["text"] = "Agora? Que horas são?"
        r = await client.post("/api/kora/voz", json=body)
        events = [json.loads(x) for x in r.text.splitlines() if x.strip()]
        kinds = [e["t"] for e in events]
        assert "nowake" not in kinds and "audio" in kinds, kinds
        assert HORA_FALADA.match(next(e for e in events if e["t"] == "sent")["d"]), events
        # a nuvem comeu o "Kora" (log de 18/12, 22:24): com o modelo folgado acima do limiar, responde
        transcript["text"] = "Me lembra daqui a 10 segundos de lavar a louça."
        r = await client.post("/api/kora/voz", json={**body, "wake_score": 0.84, "wake_threshold": 0.7})
        kinds = [json.loads(x)["t"] for x in r.text.splitlines() if x.strip()]
        assert "nowake" not in kinds and "sent" in kinds, kinds
        # perto do limiar ainda confere o texto
        r = await client.post("/api/kora/voz", json={**body, "wake_score": 0.72, "wake_threshold": 0.7})
        kinds = [json.loads(x)["t"] for x in r.text.splitlines() if x.strip()]
        assert "nowake" in kinds and "sent" not in kinds, kinds

    asyncio.run(run())
    print(f"{provider}: ok")


if __name__ == "__main__":
    if len(sys.argv) > 1:          # processo filho: um provedor por processo (a config é lida ao importar)
        check(sys.argv[1])
        sys.exit(0)
    for provider, key in (("elevenlabs", "ELEVENLABS_API_KEY"), ("cartesia", "CARTESIA_API_KEY")):
        env = {k: v for k, v in os.environ.items() if not k.endswith("_API_KEY") and not k.startswith("KORA_")}
        # chaves vazias de propósito: assim o .env de verdade não é lido por cima
        env.update({"ELEVENLABS_API_KEY": "", "CARTESIA_API_KEY": "", "OPENROUTER_API_KEY": ""})
        env.update({key: "chave-falsa", "KORA_TTS_PROVIDER": "auto", "KORA_STT_PROVIDER": "auto", "HA_URL": ""})
        env["KORA_APRENDER"] = "off"   # não guardar os áudios do teste como se fossem uso de verdade
        subprocess.run([sys.executable, __file__, provider], env=env, check=True, cwd=ROOT)
    print("todos passaram")
