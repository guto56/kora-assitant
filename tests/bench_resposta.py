"""Benchmark: quanto tempo do fim da fala até o primeiro áudio da resposta, com a nuvem simulada.

Liga o servidor de verdade (uvicorn, numa porta local) com ElevenLabs e OpenRouter falsos que
demoram como os de verdade, e mede no cliente o tempo até o primeiro evento "audio":
  transcrição (STT)        ~300 ms
  IA, primeiro pedaço      ~450 ms, depois um pedaço a cada 20 ms
  voz, primeiro áudio      ~200 ms
  conexão nova (TCP+TLS)   ~250 ms por conexão aberta (a internet daqui até os EUA)
A conexão simulada se comporta como o HTTP/1.1 do httpx: uma conexão ocupada não serve outro
pedido ao mesmo tempo, e a ociosa é reaproveitada.

Rodar:  python tests/bench_resposta.py [rodadas]
Nada sai para a internet; não precisa de chave.
"""
from __future__ import annotations

import asyncio
import json
import os
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

STT_MS = 300
LLM_TTFT_MS = 450
LLM_TOKEN_MS = 20
TTS_FIRST_MS = 200
HANDSHAKE_MS = 250
RESPOSTA = ("A capital da França é Paris, uma das cidades mais visitadas do mundo. "
            "Ela fica às margens do rio Sena e é famosa pela Torre Eiffel.")


def _fake_transport(stats: dict):
    import httpx

    idle: dict[str, int] = {}

    class Pool(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            host = request.url.host
            if idle.get(host, 0) > 0:
                idle[host] -= 1
            else:
                stats["conexoes"] = stats.get("conexoes", 0) + 1
                await asyncio.sleep(HANDSHAKE_MS / 1000)
            await request.aread()
            resp = await route(request)

            class Body(httpx.AsyncByteStream):
                def __init__(self, inner):
                    self.inner = inner

                async def __aiter__(self):
                    async for c in self.inner:
                        yield c

                async def aclose(self):
                    idle[host] = idle.get(host, 0) + 1

            return httpx.Response(resp[0], headers=resp[1], stream=Body(resp[2]))

    async def gen(chunks):
        for delay, data in chunks:
            if delay:
                await asyncio.sleep(delay / 1000)
            yield data

    async def route(request: httpx.Request):
        url = str(request.url)
        js = {"content-type": "application/json"}
        if "speech-to-text" in url:
            stats["stt"] = stats.get("stt", 0) + 1
            return 200, js, gen([(STT_MS, json.dumps({"text": stats["fala"]}).encode())])
        if "chat/completions" in url:
            stats["llm"] = stats.get("llm", 0) + 1
            words = RESPOSTA.split(" ")
            chunks = []
            for i, w in enumerate(words):
                piece = (w if i == 0 else " " + w)
                data = {"choices": [{"delta": {"content": piece}}]}
                chunks.append((LLM_TTFT_MS if i == 0 else LLM_TOKEN_MS, f"data: {json.dumps(data)}\n\n".encode()))
            chunks.append((0, b'data: {"choices":[],"usage":{"prompt_tokens":300,"completion_tokens":40}}\n\n'))
            chunks.append((0, b"data: [DONE]\n\n"))
            return 200, {"content-type": "text/event-stream"}, gen(chunks)
        if "text-to-speech" in url:
            stats["tts"] = stats.get("tts", 0) + 1
            text = json.loads(request.content)["text"]
            n = max(1, len(text) // 12)          # ~1 pedaço de 100 ms de voz para cada 12 letras
            pcm = b"\x01\x00" * 2400
            return 200, {"content-type": "audio/pcm"}, gen([(TTS_FIRST_MS, pcm)] + [(60, pcm)] * (n - 1))
        return 200, js, gen([(5, b"{}")])

    return Pool()


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def child(rodadas: int) -> None:
    import base64

    import httpx
    import uvicorn

    sys.path.insert(0, str(ROOT))
    t_imp = time.perf_counter()
    import server
    from kora import llm, stt, tts  # noqa: F401
    t_imp = (time.perf_counter() - t_imp) * 1000

    stats: dict = {"fala": ""}
    transport = _fake_transport(stats)
    tts._CACHEABLE_LEN = 0      # sem o cache de frases curtas: cada resposta é nova, como na vida real
    llm.http = httpx.AsyncClient(transport=transport)
    tts.http = httpx.AsyncClient(transport=transport)
    from kora.skills import agenda, casa, clima, musica
    for mod in (agenda, casa, clima, musica):     # nenhuma skill sai para a internet de verdade
        mod._http = httpx.AsyncClient(transport=transport)

    port = _free_port()
    cfg = uvicorn.Config(server.app, host="127.0.0.1", port=port, log_level="warning", lifespan="on")
    srv = uvicorn.Server(cfg)
    th = threading.Thread(target=srv.run, daemon=True)
    th.start()
    while not srv.started:
        time.sleep(0.02)

    import logging
    logging.getLogger("kora").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)

    wav = (ROOT / "tests" / "fixtures" / "fala-kora.wav").read_bytes()
    base = f"http://127.0.0.1:{port}"

    async def turno(client: httpx.AsyncClient, url: str, body: dict, fala: str) -> dict:
        stats["fala"] = fala
        c0 = stats.get("conexoes", 0)
        t0 = time.perf_counter()
        first = None
        done = {}
        async with client.stream("POST", base + url, json=body) as r:
            async for line in r.aiter_lines():
                if not line.strip():
                    continue
                ev = json.loads(line)
                if ev["t"] == "audio" and first is None:
                    first = (time.perf_counter() - t0) * 1000
                if ev["t"] == "done":
                    done = ev["ms"]
        total = (time.perf_counter() - t0) * 1000
        return {"primeiro_audio": first, "total": total, "conexoes": stats.get("conexoes", 0) - c0, "ms": done}

    async def cenario(nome: str, url: str, body: dict, fala: str, aquecer: bool) -> dict:
        res = []
        async with httpx.AsyncClient(timeout=30) as client:
            for _ in range(rodadas):
                if aquecer:   # a caixinha chama /api/warm quando ouve "Kora", antes do fim da frase
                    await client.post(base + "/api/warm")
                    await asyncio.sleep(0.6)
                res.append(await turno(client, url, body, fala))
                await asyncio.sleep(0.05)
        p = [r["primeiro_audio"] for r in res]
        if os.getenv("BENCH_DEBUG"):
            print(nome, [r["ms"] for r in res], file=sys.stderr)
        return {"cenario": nome, "primeiro_audio_ms": round(statistics.median(p)),
                "min": round(min(p)), "max": round(max(p)),
                "total_ms": round(statistics.median(r["total"] for r in res)),
                "conexoes_novas_por_turno": round(statistics.mean(r["conexoes"] for r in res), 2)}

    voz = {"audio": base64.b64encode(wav).decode(), "audio_format": "pcm"}

    async def todos():
        out = []
        out.append(await cenario("voz + IA (aquecido no 'Kora')", "/api/kora/voz", voz,
                                 "Kora, qual é a capital da França?", True))
        out.append(await cenario("voz + skill local (hora)", "/api/kora/voz", voz, "Kora, que horas são?", True))
        out.append(await cenario("texto + IA", "/api/kora", {"text": "qual é a capital da França", "audio_format": "pcm"},
                                 "", False))
        # custo do servidor sem a nuvem: o mesmo turno com todos os atrasos zerados
        return out

    results = asyncio.run(todos())
    for r in results:
        print(json.dumps(r, ensure_ascii=False))

    # custo próprio do servidor por pedido (skills locais e /api/health), sem rede
    async def proprio():
        from kora import skills
        from kora.skills import Ctx
        frases = ["que horas são", "liga a luz da sala", "qual a capital da frança", "põe leite na lista de compras",
                  "vai chover amanhã", "toca uma música", "me conta uma piada", "para"]
        n = 300
        t = time.perf_counter()
        for i in range(n):
            await server.router.route(frases[i % len(frases)], [], {})
        rota_us = (time.perf_counter() - t) / n * 1e6
        async with httpx.AsyncClient() as client:
            await client.get(base + "/api/health")
            t = time.perf_counter()
            for _ in range(50):
                await client.get(base + "/api/health")
            health_ms = (time.perf_counter() - t) / 50 * 1000
        del skills, Ctx
        return {"roteador_us_por_pedido": round(rota_us), "api_health_ms": round(health_ms, 2)}

    extra = asyncio.run(proprio())
    rss = int(open("/proc/self/statm").read().split()[1]) * os.sysconf("SC_PAGE_SIZE") / 1e6 if os.path.exists("/proc/self/statm") else 0
    extra.update({"import_server_ms": round(t_imp), "rss_mb": round(rss)})
    print(json.dumps(extra, ensure_ascii=False))
    srv.should_exit = True
    th.join(5)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--child":
        child(int(sys.argv[2]))
        sys.exit(0)
    rodadas = int(sys.argv[1]) if len(sys.argv) > 1 else 5
    env = {k: v for k, v in os.environ.items() if not k.endswith("_API_KEY") and not k.startswith("KORA_")}
    env.update({"ELEVENLABS_API_KEY": "chave-falsa", "CARTESIA_API_KEY": "", "OPENROUTER_API_KEY": "chave-falsa",
                "KORA_TTS_PROVIDER": "elevenlabs", "KORA_STT_PROVIDER": "elevenlabs", "HA_URL": "",
                "KORA_APRENDER": "off", "KORA_DADOS": tempfile.mkdtemp(prefix="kora-bench-")})
    subprocess.run([sys.executable, __file__, "--child", str(rodadas)], env=env, check=True, cwd=ROOT)
