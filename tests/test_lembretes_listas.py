"""Lembretes e listas: entender o pedido, guardar no servidor, sobreviver a reiniciar e tocar
na caixinha na hora certa. Sem internet e sem chave (pasta temporária em KORA_DADOS).

Rodar:  python tests/test_lembretes_listas.py
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["KORA_DADOS"] = tempfile.mkdtemp(prefix="kora-teste-")
for k in ("ELEVENLABS_API_KEY", "CARTESIA_API_KEY", "HA_URL", "HA_TOKEN", "OPENROUTER_API_KEY"):
    os.environ[k] = ""
os.environ["KORA_TZ"] = "America/Cuiaba"

from fastapi.testclient import TestClient  # noqa: E402

import server  # noqa: E402
from kora import config, dados, router, skills  # noqa: E402
from kora.skills import lembretes  # noqa: E402

TZ = config.tz()


def fala(text: str, history: list | None = None) -> str:
    r = asyncio.run(router.route(text, history or [], {}))
    assert r.kind == "local", (text, r.kind)
    return r.reply or ""


def limpa() -> None:
    dados.gravar("lembretes.json", [])
    dados.gravar("listas.json", {})


# ---------------------------------------------------------------- lembretes
def test_cria_lembrete_com_hora_e_daqui_a() -> None:
    limpa()
    antes = time.time()
    r = fala("Kora, daqui a 20 minutos me lembra de tirar o bolo")
    # perto da meia-noite vira "amanhã" e de 0 a 1 h é "à 0:20", "à 1:20"
    assert __import__("re").match(r"Vou te lembrar de tirar o bolo (hoje|amanhã) (às|à) ", r), r
    item = lembretes.todos()[0]
    assert item["texto"] == "tirar o bolo"
    assert abs(item["quando"] / 1000 - (antes + 1200)) < 5
    r = fala("me lembra amanhã às 9 de ligar pro médico")
    assert r == "Vou te lembrar de ligar pro médico amanhã às 9 horas.", r
    quando = datetime.fromtimestamp(lembretes.todos()[-1]["quando"] / 1000, TZ)
    assert (quando.hour, quando.minute) == (9, 0)
    assert fala("cria um lembrete pra pagar a fatura amanhã às 10").startswith("Vou te lembrar de pagar a fatura amanhã")
    assert fala("me lembra às 18h de comprar pão").startswith("Vou te lembrar de comprar pão ")


def test_pergunta_o_que_falta() -> None:
    limpa()
    q = fala("me lembra de regar as plantas")
    assert q == "Quando eu te lembro de regar as plantas?", q
    r = fala("amanhã às 8 da noite", [{"role": "user", "content": "me lembra de regar as plantas"},
                                      {"role": "assistant", "content": q}])
    assert r == "Vou te lembrar de regar as plantas amanhã às 20 horas.", r
    assert fala("me lembra amanhã às 7") == lembretes.PERGUNTA_O_QUE
    r = fala("tomar remédio", [{"role": "assistant", "content": lembretes.PERGUNTA_O_QUE}])
    assert r == "Vou te lembrar de tomar remédio amanhã às 7 horas.", r


def test_consulta_e_cancela() -> None:
    limpa()
    assert fala("quais são meus lembretes") == "Você não tem nenhum lembrete."
    fala("me lembra amanhã às 9 de ligar pro médico")
    fala("me lembra amanhã às 10 de pagar a conta de luz")
    r = fala("quais são meus lembretes?")
    assert r.startswith("Você tem 2 lembretes: ligar pro médico, amanhã às 9 horas; pagar a conta de luz"), r
    assert fala("cancela o lembrete do médico") == "Apaguei o lembrete de ligar pro médico."
    assert [i["texto"] for i in lembretes.todos()] == ["pagar a conta de luz"]
    fala("me lembra amanhã às 11 de buscar a encomenda")
    assert fala("apaga todos os lembretes") == "Apaguei todos os lembretes."
    assert lembretes.todos() == []


def test_sobrevive_a_reiniciar() -> None:
    limpa()
    fala("me lembra amanhã às 9 de ligar pro médico")
    bruto = json.loads(dados.caminho("lembretes.json").read_text("utf-8"))
    assert bruto[0]["texto"] == "ligar pro médico"
    assert oct(dados.caminho("lembretes.json").stat().st_mode & 0o777) == "0o600"


def test_caixinha_toca_na_hora() -> None:
    limpa()
    agora = int(time.time() * 1000)
    dados.gravar("lembretes.json", [
        {"id": "a1", "texto": "tirar o bolo", "quando": agora - 1000, "criado": agora - 60000},
        {"id": "b2", "texto": "ligar pro médico", "quando": agora + 3_600_000, "criado": agora},
        {"id": "c3", "texto": "regar as plantas", "quando": agora - 3_600_000, "criado": agora - 7_200_000},
    ])
    with TestClient(server.app, base_url="http://localhost") as client:
        venc = client.get("/api/health").json()["lembretes"]
        assert [v["id"] for v in venc] == ["c3", "a1"], venc
        r = client.post("/api/lembretes/a1/tocar", json={"tts": "browser"})
        evs = [json.loads(x) for x in r.text.splitlines() if x.strip()]
        assert evs[-1]["t"] == "done" and evs[-1]["reply"] == "Lembrete: tirar o bolo.", evs
        # segunda vez (outra aba): já foi, fica quieta
        r = client.post("/api/lembretes/a1/tocar", json={"tts": "browser"})
        assert [json.loads(x) for x in r.text.splitlines() if x.strip()][-1]["reply"] == ""
        # atrasado (servidor desligado na hora): diz de quando era
        r = client.post("/api/lembretes/c3/tocar", json={"tts": "browser"})
        reply = [json.loads(x) for x in r.text.splitlines() if x.strip()][-1]["reply"]
        assert reply.startswith(("Lembrete das ", "Lembrete da ", "Lembrete do ", "Lembrete de ")) and reply.endswith(": regar as plantas."), reply
        assert [v["id"] for v in client.get("/api/health").json()["lembretes"]] == []
        skills.ligar("lembretes", False)
        try:
            dados.gravar("lembretes.json", [{"id": "d4", "texto": "x", "quando": agora - 1, "criado": agora}])
            assert client.get("/api/health").json()["lembretes"] == []
        finally:
            skills.ligar("lembretes", True)


def test_frase_de_entrega() -> None:
    base = datetime.now(TZ).replace(hour=18, minute=0, second=0, microsecond=0)
    item = {"texto": "comprar pão", "quando": int(base.timestamp() * 1000)}
    assert lembretes.frase_entrega(item, item["quando"] + 30_000) == "Lembrete: comprar pão."
    assert lembretes.frase_entrega(item, item["quando"] + 3_600_000).endswith("18 horas: comprar pão.")


# ---------------------------------------------------------------- listas
def test_lista_de_compras() -> None:
    limpa()
    assert fala("o que tem na lista?") == "A lista de compras está vazia."
    assert fala("Kora, coloca arroz e feijão na lista de compras") == "Coloquei arroz e feijão na lista de compras."
    assert fala("adiciona dois litros de leite, pão e café à lista") == "Coloquei dois litros de leite, pão e café na lista de compras."
    assert fala("põe arroz na lista") == "Arroz já está na lista de compras."
    assert fala("o que tem na lista de compras?") == "Na lista de compras tem arroz, feijão, dois litros de leite, pão e café."
    assert fala("tira o arroz da lista") == "Tirei arroz da lista de compras."
    assert fala("tira o leite da lista") == "Tirei dois litros de leite da lista de compras."
    assert fala("tira banana da lista") == "Não achei banana na lista de compras."
    assert dados.ler("listas.json", {}) == {"compras": ["feijão", "pão", "café"]}
    assert fala("limpa a lista de compras") == "Limpei a lista de compras."
    assert fala("o que tem na lista") == "A lista de compras está vazia."


def test_outras_listas() -> None:
    limpa()
    assert fala("coloca ligar pro banco na lista de tarefas") == "Coloquei ligar pro banco na lista de tarefas."
    fala("coloca sabão na lista")
    assert fala("quais listas eu tenho?") == "Você tem a lista de tarefas e compras."
    assert fala("lê a lista de tarefas") == "Na lista de tarefas tem ligar pro banco."
    assert skills.get("listas").para_menu()["status"]["texto"] == "tarefas: 1 item, compras: 1 item"


def test_nao_pega_conversa_normal() -> None:
    for t in ["qual a capital da França", "me conta uma piada", "o que é uma lista encadeada"]:
        assert asyncio.run(router.route(t, [], {})).kind == "llm", t
    assert fala("timer de 10 minutos") == "Timer de 10 minutos."


def test_desligadas() -> None:
    limpa()
    skills.ligar("listas", False)
    skills.ligar("lembretes", False)
    try:
        assert fala("coloca arroz na lista") == "A skill Listas está desligada. Dá pra ligar no menu Skills."
        assert fala("me lembra amanhã às 9 de ligar pro médico") == "A skill Lembretes está desligada. Dá pra ligar no menu Skills."
        assert dados.ler("listas.json", {}) == {} and lembretes.todos() == []
    finally:
        skills.ligar("listas", True)
        skills.ligar("lembretes", True)


if __name__ == "__main__":
    failed = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("ok  ", name)
            except Exception as exc:  # noqa: BLE001
                failed += 1
                print("FALHOU", name, type(exc).__name__, exc)
    sys.exit(1 if failed else 0)
