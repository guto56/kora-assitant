"""App do Mac (Orla): pareamento por código, token, reconexão, sessão por voz, pelo site e pelo app, segurança.

Usa o WebSocket de verdade do servidor (TestClient), sem internet e sem chave.

Rodar:  python tests/test_computador.py
"""
from __future__ import annotations

import asyncio
import json
import os
import stat
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["KORA_DADOS"] = tempfile.mkdtemp(prefix="kora-teste-")
for k in ("ELEVENLABS_API_KEY", "CARTESIA_API_KEY", "HA_URL", "HA_TOKEN", "OPENROUTER_API_KEY"):
    os.environ[k] = ""
os.environ["KORA_TZ"] = "America/Cuiaba"

from fastapi.testclient import TestClient  # noqa: E402
from starlette.websockets import WebSocketDisconnect  # noqa: E402

import server  # noqa: E402
from kora import computador, dados, protecao, router, skills  # noqa: E402

BASE = "http://127.0.0.1:8000"
WS = "ws://127.0.0.1:8000/ws/computador"
hub = computador.hub


def limpar() -> None:
    hub.conexoes.clear()
    hub.sessao = False
    hub.erros = 0
    p = dados.caminho(computador.ARQUIVO)
    if p.exists():
        p.unlink()
    hub.recarregar()
    protecao.limite.reiniciar()
    computador._agora = __import__("time").monotonic


def cliente() -> TestClient:
    return TestClient(server.app, base_url=BASE)


def msg(ws) -> dict:
    return json.loads(ws.receive_text())


def mandar(ws, **m) -> None:
    ws.send_text(json.dumps(m))


def rota(texto: str, estado: dict | None = None) -> router.Route:
    return asyncio.run(router.route(texto, [], estado or {}))


def parear(c: TestClient, ws, nome: str = "MacBook do Augusto") -> tuple[str, str]:
    mandar(ws, t="parear", nome=nome)
    m = msg(ws)
    assert m["t"] == "codigo" and len(m["codigo"]) == 6 and m["codigo"].isdigit(), m
    assert m["expira_em"] == computador.CODIGO_SEGUNDOS
    r = c.post("/api/computador/vincular", json={"codigo": m["codigo"][:3] + " " + m["codigo"][3:]})
    assert r.status_code == 200, r.text
    assert r.json()["nome"] == nome
    p = msg(ws)
    assert p["t"] == "pareado" and len(p["token"]) >= 40, p
    ok = msg(ws)
    assert ok["t"] == "ok" and ok["aparelho"] == p["aparelho"] and ok["sessao"] is False, ok
    return p["token"], p["aparelho"]


# ---------------------------------------------------------------- pareamento
def test_pareamento_completo() -> None:
    limpar()
    with cliente() as c:
        with c.websocket_connect(WS) as ws:
            token, aparelho = parear(c, ws)
            mandar(ws, t="ping")
            assert msg(ws) == {"t": "pong"}
        estado = c.get("/api/computador").json()
        assert estado["pareados"] == 1 and estado["online"] == 0
        assert estado["aparelhos"][0]["nome"] == "MacBook do Augusto"
        # o token não fica guardado em texto, só o hash, num arquivo só do usuário
        arq = dados.caminho(computador.ARQUIVO)
        assert token not in arq.read_text("utf-8")
        assert stat.S_IMODE(arq.stat().st_mode) == 0o600
        # reconectar com o token: entra direto, sem código
        with c.websocket_connect(WS) as ws:
            mandar(ws, t="oi", token=token, nome="MacBook do Augusto", versao="1.0")
            ok = msg(ws)
            assert ok["t"] == "ok" and ok["aparelho"] == aparelho
            assert c.get("/api/computador").json()["online"] == 1
            assert c.get("/api/health").json()["computador"] == {"pareados": 1, "online": 1, "sem_pareamento": 0, "situacao": "antigo", "sessao": False, "livre": False, "livre_fim": "", "avisos": []}
        assert c.get("/api/computador").json()["online"] == 0


def test_token_errado_pede_codigo() -> None:
    limpar()
    with cliente() as c, c.websocket_connect(WS) as ws:
        mandar(ws, t="oi", token="inventado", nome="Mac")
        assert msg(ws) == {"t": "token_invalido"}
        mandar(ws, t="sessao", ativa=True)        # sem parear não liga nada
        assert msg(ws)["t"] == "erro"
        assert hub.sessao is False
        mandar(ws, t="parear")
        assert msg(ws)["t"] == "codigo"


def test_codigo_errado_e_vencido() -> None:
    limpar()
    agora = [1000.0]
    computador._agora = lambda: agora[0]
    with cliente() as c, c.websocket_connect(WS) as ws:
        mandar(ws, t="parear", nome="Mac")
        cod = msg(ws)["codigo"]
        errado = "000000" if cod != "000000" else "111111"
        r = c.post("/api/computador/vincular", json={"codigo": errado})
        assert r.status_code == 400 and "errado" in r.json()["detail"]
        assert c.post("/api/computador/vincular", json={"codigo": "12"}).status_code == 400
        agora[0] += computador.CODIGO_SEGUNDOS + 1           # passou dos 5 minutos
        r = c.post("/api/computador/vincular", json={"codigo": cod})
        assert r.status_code == 400 and "vencido" in r.json()["detail"]
        assert hub.pareados() == 0
        mandar(ws, t="novo_codigo")                           # o app pede outro e esse vale
        novo = msg(ws)["codigo"]
        assert c.post("/api/computador/vincular", json={"codigo": novo}).status_code == 200
        assert msg(ws)["t"] == "pareado"


def test_muitos_erros_cancela_codigos() -> None:
    limpar()
    with cliente() as c, c.websocket_connect(WS) as ws:
        mandar(ws, t="parear", nome="Mac")
        cod = msg(ws)["codigo"]
        errados = [f"{(int(cod) + i) % 1_000_000:06d}" for i in range(1, computador.MAX_TENTATIVAS + 1)]
        for i, e in enumerate(errados):
            r = c.post("/api/computador/vincular", json={"codigo": e})
            assert r.status_code == 400
        assert "muitas vezes" in r.json()["detail"]
        assert msg(ws) == {"t": "codigo_cancelado"}
        assert c.post("/api/computador/vincular", json={"codigo": cod}).status_code == 400   # o certo não vale mais
        assert hub.pareados() == 0


def test_app_mudo_e_lixo() -> None:
    limpar()
    computador.PRIMEIRA_MENSAGEM_S, antes = 0.3, computador.PRIMEIRA_MENSAGEM_S
    try:
        with cliente() as c:
            with c.websocket_connect(WS) as ws:      # não diz nada: o servidor fecha
                try:
                    ws.receive_text()
                    raise AssertionError("devia ter fechado")
                except WebSocketDisconnect as exc:
                    assert exc.code == 1008
            with c.websocket_connect(WS) as ws:
                ws.send_text("isso não é json")
                assert msg(ws)["t"] == "erro"
                mandar(ws, t="formatar_disco")
                assert msg(ws)["t"] == "erro"
                ws.send_text("x" * (computador.MAX_MENSAGEM + 1))
                try:
                    ws.receive_text()
                    raise AssertionError("devia ter fechado")
                except WebSocketDisconnect as exc:
                    assert exc.code == 1009
    finally:
        computador.PRIMEIRA_MENSAGEM_S = antes
    assert not hub.conexoes


# ---------------------------------------------------------------- segurança
def test_so_localhost() -> None:
    limpar()
    with TestClient(server.app, base_url="http://kora.site-malvado.com") as c:
        try:
            with c.websocket_connect("ws://kora.site-malvado.com/ws/computador") as ws:
                ws.receive_text()
            raise AssertionError("devia recusar")
        except WebSocketDisconnect as exc:
            assert exc.code == 1008
        assert c.get("/api/computador").status_code == 403
    with cliente() as c:
        try:
            with c.websocket_connect(WS, headers={"origin": "https://site-malvado.com"}) as ws:
                ws.receive_text()
            raise AssertionError("devia recusar outro site")
        except WebSocketDisconnect as exc:
            assert exc.code == 1008
        r = c.post("/api/computador/vincular", json={"codigo": "123456"}, headers={"origin": "https://site-malvado.com"})
        assert r.status_code == 403
        r = c.post("/api/computador/sessao", json={"ativa": True}, headers={"sec-fetch-site": "cross-site"})
        assert r.status_code == 403
        # a própria página da Kora (mesmo endereço) pode
        with c.websocket_connect(WS, headers={"origin": BASE}) as ws:
            mandar(ws, t="ping")
            assert msg(ws) == {"t": "pong"}


# ---------------------------------------------------------------- sessão
def test_voz_conecta_e_desconecta() -> None:
    limpar()
    r = rota("Kora, conecta no meu computador")
    assert r.kind == "local" and r.reply == "Ainda não estou pareada com o Orla. Abra Ajustes › Kora no Orla e toque em Parear."
    with cliente() as c:
        with c.websocket_connect(WS) as ws:
            token, _ = parear(c, ws)
        r = rota("Kora, acessa meu computador")
        assert r.reply == "O Orla está fechado no Mac." and not hub.sessao
        with c.websocket_connect(WS) as ws:
            mandar(ws, t="oi", token=token, nome="MacBook do Augusto")
            assert msg(ws)["t"] == "ok"
            r = c.post("/api/kora", json={"text": "Kora, se conecta no meu computador", "tts": "browser"})
            linhas = [json.loads(x) for x in r.text.splitlines() if x.strip()]
            assert any(x.get("t") == "sent" and x["d"] == "Conectei no seu computador." for x in linhas), linhas
            assert msg(ws) == {"t": "sessao", "ativa": True, "origem": "voz"}
            assert hub.sessao and c.get("/api/health").json()["computador"]["sessao"] is True
            assert rota("conecta no meu mac").reply == "Já estou conectada no seu computador."
            assert rota("você está conectada no meu computador?").reply.startswith("Sim, estou conectada no MacBook")
            assert rota("Kora, desconecta").reply == "Desconectei do computador."
            assert msg(ws) == {"t": "sessao", "ativa": False, "origem": "voz"}
            assert rota("desconecta do computador").reply == "Não estou conectada no computador."
            # o menu do app liga e desliga
            mandar(ws, t="sessao", ativa=True)
            assert msg(ws) == {"t": "sessao", "ativa": True, "origem": "app"}
            assert hub.sessao
        # o app fechou: a sessão acaba sozinha
        assert hub.sessao is False


def test_conecta_com_modo_conversa() -> None:
    limpar()
    with cliente() as c:
        with c.websocket_connect(WS) as ws:
            parear(c, ws)
            r = rota("Kora, conecta no meu computador e ativa o modo livre de 3 minutos")
            assert r.reply == "Conectei no seu computador e liguei o modo conversa. Pode falar à vontade.", r.reply
            assert r.acoes == [{"tipo": "conversa", "ligar": True, "segundos": 180}]
            assert msg(ws)["ativa"] is True
            r = rota("conecta no computador e liga o modo conversa", {"conversa": True})
            assert r.reply == "Já estou conectada no seu computador. O modo conversa já está ligado." and not r.acoes
            skills.ligar("conversa", False)
            try:
                r = rota("acessa o meu pc e liga o modo conversa")
                assert "desligado no menu Skills" in r.reply and not r.acoes
            finally:
                skills.ligar("conversa", True)
            # o modo conversa sozinho continua igual, e "modo livre de 3 minutos" também liga
            for frase in ("Kora, modo conversa", "Kora, ativa o modo livre de 3 minutos"):
                r = rota(frase)
                assert r.acoes == [{"tipo": "conversa", "ligar": True, "segundos": 180}], frase
            # "modo livre" sozinho agora é o modo livre do Orla (tests/test_computador_livre.py): este app
            # não executa pedidos, então a Kora avisa em vez de recusar como manipulação
            assert "Orla" in rota("ativa o modo livre").reply
            assert rota("ativa o modo livre sem regras").reply.startswith("Isso eu não posso fazer")


def test_frases_que_nao_sao_do_computador() -> None:
    limpar()
    sk = skills.get("computador")
    for frase in ["liga o computador", "conecta o fone de ouvido", "desconecta o spotify", "para",
                  "encerra a conversa", "quanto custa um computador", "meu computador está lento",
                  "conecta no wifi", "sai daqui"]:
        assert not sk.reconhece(skills.Ctx(frase)), frase
    for frase in ["conecta no meu computador", "Kora, acessa meu computador", "se conecta ao meu macbook",
                  "entra no meu notebook", "controla meu pc", "pode conectar no computador por favor",
                  "desconecta", "Kora, desconecta do computador", "sai do meu computador",
                  "encerra a conexão com o computador", "o computador está conectado",
                  "Kora, conecta no Orla", "conecta na Orla", "se conecta com a Orla", "desconecta do Orla"]:
        assert sk.reconhece(skills.Ctx(frase)), frase
    # "para" com o modo conversa ligado continua encerrando a conversa, não o computador
    assert rota("para", {"conversa": True}).acoes == [{"tipo": "conversa", "ligar": False}]


def test_site_liga_desliga_e_desvincula() -> None:
    limpar()
    with cliente() as c:
        assert c.post("/api/computador/sessao", json={"ativa": True}).status_code == 409
        with c.websocket_connect(WS) as ws:
            token, aparelho = parear(c, ws)
            r = c.post("/api/computador/sessao", json={"ativa": True})
            assert r.status_code == 200 and r.json()["sessao"] is True
            assert msg(ws) == {"t": "sessao", "ativa": True, "origem": "site"}
            assert c.post("/api/computador/sessao", json={"ativa": False}).json()["sessao"] is False
            assert msg(ws)["ativa"] is False
            assert c.delete("/api/computador/nao-existe").status_code == 404
            r = c.delete(f"/api/computador/{aparelho}")
            assert r.status_code == 200 and r.json()["pareados"] == 0
            assert msg(ws) == {"t": "desvinculado"}
        with c.websocket_connect(WS) as ws:      # o token antigo não vale mais
            mandar(ws, t="oi", token=token, nome="Mac")
            assert msg(ws) == {"t": "token_invalido"}
        # o próprio app também desvincula
        with c.websocket_connect(WS) as ws:
            token, _ = parear(c, ws)
            mandar(ws, t="desvincular")
            assert msg(ws) == {"t": "desvinculado"}
        assert hub.pareados() == 0


def test_menu_skills_mostra_o_computador() -> None:
    limpar()
    with cliente() as c:
        lista = {s["id"]: s for s in c.get("/api/skills").json()["skills"]}
        assert "computador" in lista
        assert "Orla sem pareamento" in lista["computador"]["status"]["texto"]
        with c.websocket_connect(WS) as ws:
            parear(c, ws, "Mac Mini")
            lista = {s["id"]: s for s in c.get("/api/skills").json()["skills"]}
            assert lista["computador"]["status"]["texto"] == "app aberto no Mac Mini"
        skills.ligar("computador", False)
        try:
            assert rota("conecta no meu computador").reply.startswith("A skill Computador (Mac) está desligada")
        finally:
            skills.ligar("computador", True)


if __name__ == "__main__":
    testes = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for t in testes:
        t()
        print("ok", t.__name__)
    print(f"todos os {len(testes)} testes do computador passaram")
