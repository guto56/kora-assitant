"""A Kora não inventa: hora local, pesquisa na web para o que muda, "não sei" sem ferramenta.

Finge ser o OpenRouter (httpx.MockTransport), sem chave real e sem internet, e confere o que
o servidor manda para o modelo em cada pergunta.

Rodar:  python tests/test_sem_inventar.py
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
os.environ.setdefault("KORA_DADOS", __import__("tempfile").mkdtemp(prefix="kora-teste-"))  # não mexe nos seus ajustes
sys.path.insert(0, str(ROOT))
for k in ("ELEVENLABS_API_KEY", "CARTESIA_API_KEY", "HA_URL", "HA_TOKEN"):
    os.environ[k] = ""
os.environ["OPENROUTER_API_KEY"] = "teste"
os.environ["KORA_WEB_SEARCH"] = "on"

import httpx  # noqa: E402

import server  # noqa: E402
from kora import config, llm, router  # noqa: E402
from kora.text import strip_wake  # noqa: E402


# ---------------------------------------------------------------- roteador

def test_nome_errado_no_comeco() -> None:
    casos = {
        "Corre, que horas são?": "que horas são?",
        "Cora, o que você faz?": "o que você faz?",
        "Agora, qual é o valor do Bitcoin atualmente?": "qual é o valor do Bitcoin atualmente?",
        "Kora acende a luz": "acende a luz",
        "Acende a luz, Kora": "Acende a luz",
        "agora são duas horas": "agora são duas horas",  # sem vírgula: é fala normal
        "Ok, acende a luz": "Ok, acende a luz",
        "Kora": "",
    }
    for dito, esperado in casos.items():
        assert strip_wake(dito) == esperado, (dito, strip_wake(dito))


def test_hora_e_data_locais() -> None:
    for t in ["que horas são?", "que horas são agora", "você sabe que horas são", "me diz que horas são",
              "que horas são por favor", "horas", "qual é a hora"]:
        r = asyncio.run(router.route(t, []))
        assert r.kind == "local" and r.reply and any(w in r.reply for w in ("Agora", "São", "meia", "hora", "meio-dia")), (t, r)
    assert asyncio.run(router.route("que dia é hoje", [])).kind == "local"


def test_vai_para_a_web() -> None:
    # Clima não vem mais da web: a skill Clima responde pelo Open-Meteo (tests/test_skills.py).
    for t in ["qual é o valor da ação da Petrobras atualmente?", "quanto tá a gasolina", "quem ganhou o jogo do Flamengo",
              "notícias do Flamengo", "quanto custa um iPhone 17",
              "pesquisa o preço da gasolina", "a farmácia tá aberta agora"]:
        assert router.needs_web(t), t
        assert asyncio.run(router.route(t, [])).kind == "web", t


def test_conversa_nao_vai_para_a_web() -> None:
    for t in ["o que você faz?", "qual a capital da França", "me conta uma piada", "por que o céu é azul",
              "o que é cotação", "explica o que é inflação", "boa tarde"]:
        assert not router.needs_web(t), t
        r = asyncio.run(router.route(t, []))
        assert r.kind == "llm", (t, r.kind)
        assert router.WEB_TOOL in r.tools, t  # pode pesquisar se precisar, em vez de chutar


def test_prompt_proibe_inventar() -> None:
    msgs = router.build_messages("onde você viu meu compromisso do dentista?", [], [])
    system = msgs[0]["content"]
    assert "nunca invente" in system and "agenda" in system and "pesquisar_web" in system
    hora = msgs[-2]
    assert hora["role"] == "system" and hora["content"].startswith("Agora são "), hora
    n = router.now()
    assert f"{n.hour:02d}:" in hora["content"], hora


# ---------------------------------------------------------------- servidor com OpenRouter falso

class FakeOpenRouter:
    """Responde em SSE. Sem plugin web e com ferramenta: pede a pesquisa (como um modelo faria)."""

    def __init__(self) -> None:
        self.bodies: list[dict] = []

    @staticmethod
    def sse(chunks: list[dict]) -> httpx.Response:
        text = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
        return httpx.Response(200, text=text, headers={"content-type": "text/event-stream"})

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.bodies.append(body)
        user = body["messages"][-1]["content"]
        if body.get("plugins"):
            return self.sse([{"choices": [{"delta": {"content": "Pelos resultados de agora, o Bitcoin está em X dólares."}}]}])
        if "pirâmide" in user and any(t["function"]["name"] == "pesquisar_web" for t in body.get("tools", [])):
            call = {"index": 0, "id": "c1", "function": {"name": "pesquisar_web", "arguments": '{"consulta":"altura pirâmide"}'}}
            return self.sse([{"choices": [{"delta": {"tool_calls": [call]}}]}])
        return self.sse([{"choices": [{"delta": {"content": "Ainda não tenho acesso à sua agenda."}}]}])


async def ask(text: str) -> list[dict]:
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url="http://localhost")
    r = await client.post("/api/kora", json={"text": text, "tts": "browser"})
    assert r.status_code == 200, r.text
    return [json.loads(line) for line in r.text.splitlines() if line.strip()]


def test_servidor() -> None:
    fake = FakeOpenRouter()
    llm.http = httpx.AsyncClient(transport=httpx.MockTransport(fake))
    router.register_builtin()

    # hora: não chama o modelo
    ev = asyncio.run(ask("Corre, que horas são?"))
    done = ev[-1]
    assert done["route"] == "local" and not fake.bodies, done

    # bitcoin: uma chamada só, com o plugin web, sem ferramentas
    ev = asyncio.run(ask("Agora, qual é o valor da ação da Petrobras atualmente?"))
    assert ev[-1]["route"] == "web", ev[-1]
    b = fake.bodies[-1]
    p = b["plugins"][0]
    assert p["id"] == "web" and p["engine"] == config.WEB_ENGINE and p["max_results"] == config.WEB_RESULTS
    assert p["mode"] == (config.WEB_MODE or "fast") and "tools" not in b, b
    assert b["messages"][-2]["content"].startswith("Agora são "), b["messages"][-2]
    assert any(e["t"] == "tool" and e["name"] == "pesquisar_web" for e in ev)

    # agenda: vai pro modelo com a ferramenta de pesquisa, e o prompt diz que não há agenda
    n = len(fake.bodies)
    ev = asyncio.run(ask("onde você puxou esse meu compromisso do dentista?"))
    b = fake.bodies[n]
    assert ev[-1]["route"] == "llm" and "plugins" not in b
    assert "pesquisar_web" in [t["function"]["name"] for t in b["tools"]]
    assert "agenda" in b["messages"][0]["content"]

    # o modelo pede pesquisa por conta própria: refaz com a web ligada
    n = len(fake.bodies)
    ev = asyncio.run(ask("qual a altura da pirâmide de Gizé"))
    assert len(fake.bodies) == n + 2 and fake.bodies[-1].get("plugins") and "tools" not in fake.bodies[-1]
    assert "Bitcoin" in ev[-1]["reply"]  # resposta do fake com plugin

    # desligado: sem pesquisa e sem a ferramenta
    config.WEB_SEARCH = False
    try:
        assert not router.needs_web("quanto tá a gasolina")
        r = asyncio.run(router.route("quanto tá a gasolina", []))
        assert r.kind == "llm" and router.WEB_TOOL not in r.tools
    finally:
        config.WEB_SEARCH = True


if __name__ == "__main__":
    failed = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("ok  ", name)
            except AssertionError as exc:
                failed += 1
                print("FALHOU", name, exc)
    sys.exit(1 if failed else 0)
