"""Skills da Kora: registro, menu Skills, liga/desliga, timers, comandos rápidos, casa e modo conversa.

Sem chave real e sem internet. Os ajustes vão para uma pasta temporária (KORA_DADOS).

Rodar:  python tests/test_skills.py
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import time
from datetime import datetime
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
from kora.skills import numeros  # noqa: E402
from kora.skills.timers import nome_do_timer  # noqa: E402

TZ = config.tz()


def rota(text: str, estado: dict | None = None, history: list | None = None) -> router.Route:
    return asyncio.run(router.route(text, history or [], estado or {}))


def agora_ms() -> int:
    return int(time.time() * 1000)


# ---------------------------------------------------------------- números e horários
def test_duracoes() -> None:
    casos = {"timer de dez minutos": 600, "um minuto e meio": 90, "uma hora e meia": 5400, "meia hora": 1800,
             "duas horas e quinze minutos": 8100, "5 min": 300, "90 segundos": 90, "1 hora e 20": 4800,
             "1h30": 5400, "vinte e cinco minutos": 1500, "cento e vinte segundos": 120}
    for texto, seg in casos.items():
        d = numeros.duracao(texto)
        assert d and d[0] == seg, (texto, d)


def test_horarios() -> None:
    base = datetime(2026, 12, 17, 21, 40, tzinfo=TZ)
    casos = {"às 18h": (12, 18, 18, 0), "daqui a 20 minutos": (17, 22, 0, None), "às 21:45": (17, 21, 21, 45),
             "às 21:30": (18, 21, 21, 30), "amanhã às 7": (18, 7, 7, 0), "às 6 e meia": (18, 6, 6, 30),
             "às 3 da tarde": (18, 15, 15, 0), "ao meio dia": (18, 12, 12, 0)}
    for texto, (dia, hora, _h, minuto) in casos.items():
        h = numeros.horario(texto, base)
        assert h, texto
        q = h[0]
        if texto == "às 18h":
            assert (q.day, q.hour) == (18, 18), (texto, q)
            continue
        assert (q.day, q.hour) == (dia, hora), (texto, q)
        if minuto is not None:
            assert q.minute == minuto, (texto, q)
    assert numeros.falar_quando(datetime(2026, 12, 18, 7, 30, tzinfo=TZ), base) == "amanhã às 7:30"
    assert numeros.falar_quando(datetime(2026, 12, 17, 22, 0, tzinfo=TZ), base) == "hoje às 22 horas"


def test_nome_do_timer() -> None:
    assert nome_do_timer("timer do arroz de 15 minutos") == "arroz"
    assert nome_do_timer("timer de dois minutos e 30 segundos pro ovo") == "ovo"
    assert nome_do_timer("timer de 10 minutos") == ""
    assert nome_do_timer("timer pra pizza de 20 minutos") == "pizza"


# ---------------------------------------------------------------- timers e alarmes
def test_cria_timer() -> None:
    r = rota("Timer de 10 minutos")
    assert r.kind == "local" and r.reply == "Timer de 10 minutos.", r
    a = r.acoes[0]
    assert a["tipo"] == "timer" and a["dur"] == 600 and not a["alarme"]
    assert abs(a["fim"] - (agora_ms() + 600_000)) < 2000
    r = rota("timer do arroz de 15 minutos")
    assert r.acoes[0]["nome"] == "arroz" and "arroz" in r.reply


def test_timer_sem_duracao_pergunta_e_entende_resposta() -> None:
    r = rota("coloca um timer")
    assert r.reply == "De quanto tempo é o timer?" and not r.acoes, r
    r = rota("dez minutos", history=[{"role": "assistant", "content": r.reply}])
    assert r.acoes and r.acoes[0]["dur"] == 600, r


def test_alarme() -> None:
    r = rota("alarme para as 6 e meia")
    a = r.acoes[0]
    assert a["alarme"] and r.reply.startswith("Alarme para"), r
    quando = datetime.fromtimestamp(a["fim"] / 1000, TZ)
    assert (quando.hour, quando.minute) == (6, 30), quando
    r = rota("me acorda amanhã às 7")
    assert r.acoes and r.acoes[0]["alarme"], r
    r = rota("coloca um alarme")
    assert r.reply == "Para que horas é o alarme?", r


def test_quanto_falta_e_cancelar() -> None:
    est = {"timers": [{"id": "a", "nome": "arroz", "alarme": False, "fim": agora_ms() + 290_000},
                      {"id": "b", "nome": "ovo", "alarme": False, "fim": agora_ms() + 65_000}]}
    r = rota("quanto falta no timer?", est)
    assert "ovo" in r.reply and "arroz" in r.reply and not r.acoes
    assert rota("quanto falta pro arroz", est).reply.startswith("Faltam 4 minutos")
    r = rota("cancela o timer", est)
    assert r.reply.startswith("Qual timer") and not r.acoes
    r = rota("o do arroz", est, [{"role": "assistant", "content": r.reply}])
    assert r.acoes == [{"tipo": "cancelar_timer", "ids": ["a"]}]
    r = rota("cancela o timer do ovo", est)
    assert r.acoes == [{"tipo": "cancelar_timer", "ids": ["b"]}] and "cancelado" in r.reply
    r = rota("cancela todos os timers", est)
    assert sorted(r.acoes[0]["ids"]) == ["a", "b"]
    assert rota("cancela o timer").reply == "Não tem nenhum timer."
    assert rota("quanto falta no timer").reply == "Não tem nenhum timer."


def test_alarme_tocando_para() -> None:
    assert rota("desliga o alarme", {"tocando": True}).acoes == [{"tipo": "parar"}]


# ---------------------------------------------------------------- comandos rápidos
def test_comandos_rapidos() -> None:
    assert rota("para").acoes == [{"tipo": "parar"}] and rota("para").reply is None
    assert rota("mais alto").acoes == [{"tipo": "volume", "delta": 0.2}]
    assert rota("abaixa o volume").acoes == [{"tipo": "volume", "delta": -0.2}]
    assert rota("volume cinco").acoes == [{"tipo": "volume", "valor": 0.5}]
    hist = [{"role": "user", "content": "que dia é hoje"}, {"role": "assistant", "content": "Hoje é sexta."}]
    assert rota("repete", history=hist).reply == "Hoje é sexta."
    assert rota("repete").reply == "Ainda não falei nada."


# ---------------------------------------------------------------- liga/desliga e menu
def test_skill_desligada_avisa() -> None:
    skills.ligar("timers", False)
    try:
        r = rota("timer de 5 minutos")
        assert r.reply == "A skill Timers e alarmes está desligada. Dá pra ligar no menu Skills." and not r.acoes
        assert rota("que horas são").reply.startswith(("Agora", "São", "É"))   # as outras continuam
    finally:
        skills.ligar("timers", True)
    assert rota("timer de 5 minutos").acoes


def test_casa_sem_conexao() -> None:
    r = rota("acende a luz da sala")
    assert r.reply == "A casa ainda não está conectada. Dá pra conectar no menu Skills."
    assert rota("desliga a tomada do quarto").reply.startswith("A casa ainda não")
    skills.ligar("casa", False)
    try:
        assert "desligada" in rota("acende a luz da sala").reply
    finally:
        skills.ligar("casa", True)


def test_credenciais_ocultas_nunca_voltam() -> None:
    """Endereço/token antigos da casa (salvos antes do botão Conectar) continuam valendo,
    mas não aparecem no menu e não mudam por ele."""
    casa = skills.get("casa")
    d = skills._carregar()
    d["ajustes"]["casa"] = {"url": "http://192.168.0.10:8123", "token": "segredo-123"}
    skills._salvar()
    assert casa.ajuste("token") == "segredo-123"
    menu = casa.para_menu()
    assert "segredo-123" not in json.dumps(menu) and menu["ajustes"] == []
    assert menu["conta"] == "oauth" and menu["conta_campo"]["id"] == "url"
    skills.guardar_ajustes(casa, {"token": "outro"})            # pelo menu não muda
    assert casa.ajuste("token") == "segredo-123"
    skills.guardar_ajustes(casa, {"_limpar": ["url", "token"]})
    assert casa.ajuste("token") == "" and casa.ajuste("url") == ""
    if os.name == "posix":
        assert oct((dados.PASTA / "skills.json").stat().st_mode & 0o777) == "0o600"


def test_conversa_opcoes() -> None:
    conv = skills.get("conversa")
    assert conv.para_caixinha() == {"ativa": True, "segundos": 180}
    assert conv.ajustes == []


def _conv(texto: str, ligado: bool = False):
    from kora.skills import conversa
    return asyncio.run(conversa.SKILL.responder(skills.Ctx(texto, [], {"conversa": ligado})))


def test_modo_conversa_liga_e_desliga_por_voz() -> None:
    from kora.skills import conversa
    for frase in ("Kora, modo conversa", "liga o modo conversa", "ativa o modo conversa", "vamos conversar",
                  "Kora, conversa comigo", "entra no modo conversa"):
        r = _conv(frase)
        assert r and r.acoes == [{"tipo": "conversa", "ligar": True, "segundos": 180}], frase
        assert r.fala == conversa.LIGOU
    assert _conv("modo conversa", ligado=True).fala == conversa.JA_LIGADO
    for frase in ("encerra a conversa", "pode parar a conversa", "Kora, desliga o modo conversa", "chega de conversa",
                  "sai do modo conversa", "termina a conversa", "para a conversa"):
        r = _conv(frase)
        assert r and r.acoes == [{"tipo": "conversa", "ligar": False}] and r.fala == conversa.ENCERROU, frase
    # com o modo ligado, "para" e "chega" encerram; com ele desligado são do comando de calar
    assert _conv("para", ligado=True).acoes == [{"tipo": "conversa", "ligar": False}]
    assert _conv("chega", ligado=True).acoes == [{"tipo": "conversa", "ligar": False}]
    assert _conv("para") is None and _conv("chega") is None
    # conversa normal não liga nada
    for frase in ("como foi a conversa com o chefe", "me explica o que é conversão", "vai chover hoje"):
        assert _conv(frase) is None, frase


def test_modo_conversa_desligado_no_menu() -> None:
    conv = skills.get("conversa")
    skills.ligar(conv.id, False)
    try:
        r = asyncio.run(skills.atender(skills.Ctx("modo conversa")))
        assert r and "desligada" in r.fala and not r.acoes
    finally:
        skills.ligar(conv.id, True)


def test_registro_tem_tudo() -> None:
    ids = [s.id for s in skills.REGISTRO]
    for esperado in ("comandos", "timers", "clima", "hora", "casa", "pesquisa", "conversa"):
        assert esperado in ids, ids
    assert ids.index("comandos") < ids.index("timers") < ids.index("clima") < ids.index("casa") < ids.index("pesquisa")
    for s in skills.REGISTRO:
        m = s.para_menu()
        assert m["nome"] and m["descricao"] and isinstance(m["exemplos"], list), s.id


# ---------------------------------------------------------------- servidor: eventos e menu
def eventos(client: TestClient, body: dict) -> list[dict]:
    r = client.post("/api/kora", json={"tts": "browser", **body})
    assert r.status_code == 200, r.text
    return [json.loads(line) for line in r.text.splitlines() if line.strip()]


def test_servidor_manda_acoes() -> None:
    with TestClient(server.app, base_url="http://localhost") as client:
        evs = eventos(client, {"text": "Kora, timer de 5 minutos"})
        acao = next(e for e in evs if e["t"] == "acao")
        assert acao["tipo"] == "timer" and acao["dur"] == 300
        assert any(e["t"] == "sent" and e["d"] == "Timer de 5 minutos." for e in evs)
        evs = eventos(client, {"text": "mais alto"})
        assert any(e["t"] == "acao" and e["tipo"] == "volume" for e in evs)
        assert not any(e["t"] == "sent" for e in evs), evs   # silencioso, sem "não entendi"
        evs = eventos(client, {"text": "quanto falta",
                               "estado": {"timers": [{"id": "x", "nome": "bolo", "alarme": False, "fim": agora_ms() + 120_500}]}})
        assert any(e["t"] == "sent" and "bolo" in e["d"] for e in evs), evs


def test_modo_conversa_ignora_ruido() -> None:
    assert not server.para_kora("hm") and not server.para_kora("") and not server.para_kora("[música]")
    assert not server.para_kora("Obrigado por assistir!") and server.para_kora("e amanhã?")
    with TestClient(server.app, base_url="http://localhost") as client:
        evs = eventos(client, {"text": "hmm", "conversa": True})
        assert [e["t"] for e in evs][:1] == ["ignorado"] and not any(e["t"] == "sent" for e in evs), evs
        evs = eventos(client, {"text": "que horas são", "conversa": True})
        assert any(e["t"] == "sent" for e in evs)
        evs = eventos(client, {"text": "Obrigado por assistir!", "conversa": True, "estado": {"conversa": True}})
        assert [e["t"] for e in evs][:1] == ["ignorado"], evs


def test_servidor_modo_conversa() -> None:
    from kora.skills import conversa
    with TestClient(server.app, base_url="http://localhost") as client:
        evs = eventos(client, {"text": "Kora, modo conversa"})
        assert any(e["t"] == "acao" and e["tipo"] == "conversa" and e["ligar"] for e in evs), evs
        assert any(e["t"] == "sent" and e["d"] == conversa.LIGOU for e in evs)
        # já no modo, sem "Kora": "encerra a conversa" desliga
        evs = eventos(client, {"text": "encerra a conversa", "conversa": True, "estado": {"conversa": True}})
        assert any(e["t"] == "acao" and e["tipo"] == "conversa" and e["ligar"] is False for e in evs), evs
        r = client.post("/api/conversa/fim", json={"tts": "browser"})
        evs = [json.loads(line) for line in r.text.splitlines() if line.strip()]
        assert any(e["t"] == "sent" and e["d"] == conversa.FIM_TEMPO for e in evs), evs
        assert evs[-1]["t"] == "done" and evs[-1]["route"] == "conversa"


def test_menu_skills_api() -> None:
    with TestClient(server.app, base_url="http://127.0.0.1:8000") as client:
        assert client.get("/skills").status_code == 200
        lista = client.get("/api/skills").json()["skills"]
        assert {s["id"] for s in lista} >= {"timers", "casa", "conversa"}
        r = client.post("/api/skills/timers", json={"ativa": False})
        assert r.status_code == 200 and r.json()["ativa"] is False
        assert client.post("/api/skills/timers", json={"ativa": True}).json()["ativa"] is True
        r = client.post("/api/skills/casa", json={"ajustes": {"token": "abc-secreto"}})
        assert r.status_code == 200 and "abc-secreto" not in r.text
        assert skills.get("casa").ajuste("token") == ""             # token não entra pelo menu
        r = client.post("/api/skills/casa/conectar", json={"url": ""})
        assert r.status_code == 400 and "endereço" in r.json()["detail"]
        assert client.post("/api/skills/casa/desconectar").status_code == 200
        assert client.post("/api/skills/nao-existe", json={"ativa": True}).status_code == 404
        h = client.get("/api/health").json()
        assert h["skills"]["conversa"]["ativa"] is True


def test_menu_skills_so_neste_computador() -> None:
    with TestClient(server.app, base_url="http://127.0.0.1:8000") as client:
        assert client.get("/api/skills").status_code == 200
        r = client.post("/api/skills/timers", json={"ativa": False}, headers={"Origin": "https://site-mal.example"})
        assert r.status_code == 403
        assert skills.ativa("timers")
        assert client.get("/api/skills", headers={"Host": "kora.example.com"}).status_code == 403
        assert client.get("/api/skills", headers={"Origin": "http://localhost:8000"}).status_code == 200
    with TestClient(server.app, base_url="http://192.168.0.50:8000") as client:
        assert client.get("/api/skills").status_code == 403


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
