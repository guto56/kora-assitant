"""Bugs achados na revisão: cada teste aqui falhava antes da correção.

Horários falados ("15 pras 8", "meio-dia e meia", "12 da noite"), lembretes no passado, arquivos de
.kora/ estragados, entrada vazia e falta de chave ou de internet (tem que falar uma frase curta).
Sem internet e sem chave (pasta temporária em KORA_DADOS).

Rodar:  python tests/test_revisao.py
"""
from __future__ import annotations

import asyncio
import io
import json
import os
import sys
import tempfile
import wave
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["KORA_DADOS"] = tempfile.mkdtemp(prefix="kora-teste-")
os.environ["KORA_DADOS_APRENDER"] = tempfile.mkdtemp(prefix="kora-teste-aprender-")
for k in ("ELEVENLABS_API_KEY", "CARTESIA_API_KEY", "HA_URL", "HA_TOKEN", "OPENROUTER_API_KEY"):
    os.environ[k] = ""
os.environ["KORA_TZ"] = "America/Cuiaba"
os.environ["KORA_APRENDER"] = "off"

from fastapi.testclient import TestClient  # noqa: E402

import server  # noqa: E402
from kora import config, dados, router, stt  # noqa: E402
from kora.skills import lembretes, numeros  # noqa: E402

TZ = config.tz()


def quando(texto: str, base: datetime) -> tuple[int, int, int] | None:
    h = numeros.horario(texto, base)
    return (h[0].day, h[0].hour, h[0].minute) if h else None


# ---------------------------------------------------------------- horários falados
def test_meio_dia_e_meia_noite_com_minutos() -> None:
    base = datetime(2026, 12, 17, 8, 0, tzinfo=TZ)
    assert quando("ao meio dia e meia", base) == (17, 12, 30)
    assert quando("meio-dia e quinze", base) == (17, 12, 15)
    assert quando("meia noite e meia", base) == (18, 0, 30)
    assert quando("meia-noite e 10", base) == (18, 0, 10)


def test_minutos_pras_hora() -> None:
    base = datetime(2026, 12, 17, 6, 0, tzinfo=TZ)
    assert quando("15 pras 8", base) == (17, 7, 45)
    assert quando("quinze pras oito", base) == (17, 7, 45)
    assert quando("às dez para as oito", base) == (17, 7, 50)
    assert quando("me acorda 5 pra 7", base) == (17, 6, 55)
    assert quando("às 8 menos 15", base) == (17, 7, 45)
    assert quando("vinte pro meio dia", base) == (17, 11, 40)
    # duração com "para" não é horário
    assert numeros.horario("timer de 10 minutos para o arroz", base) is None


def test_doze_da_noite_e_meia_noite() -> None:
    base = datetime(2026, 12, 17, 20, 0, tzinfo=TZ)
    assert quando("às 12 da noite", base) == (18, 0, 0)
    assert quando("às 12 da tarde", base) == (18, 12, 0)
    assert quando("às 12 da manhã", base) == (18, 0, 0)


def test_hoje_que_ja_passou_vira_noite() -> None:
    base = datetime(2026, 12, 17, 10, 0, tzinfo=TZ)
    assert quando("hoje às 8", base) == (17, 20, 0)      # 8 da manhã já foi: é 8 da noite
    assert quando("hoje às 8 da manhã", base) == (17, 8, 0)   # disse que é de manhã: fica (já passou)
    assert quando("amanhã às 8", base) == (18, 8, 0)


def test_falar_quando() -> None:
    base = datetime(2026, 12, 17, 23, 0, tzinfo=TZ)
    assert numeros.falar_quando(datetime(2026, 12, 18, 0, 10, tzinfo=TZ), base) == "amanhã à meia-noite e 10"
    assert numeros.falar_quando(datetime(2026, 12, 16, 22, 0, tzinfo=TZ), base) == "ontem às 22 horas"
    assert numeros.falar_quando(datetime(2026, 12, 18, 1, 0, tzinfo=TZ), base) == "amanhã à 1 hora"


def test_frase_da_hora() -> None:
    from kora.skills.hora import frase_hora
    assert frase_hora(datetime(2026, 12, 17, 12, 0, tzinfo=TZ)) == "É meio-dia."
    assert frase_hora(datetime(2026, 12, 17, 0, 0, tzinfo=TZ)) == "É meia-noite."
    assert frase_hora(datetime(2026, 12, 17, 0, 15, tzinfo=TZ)) == "Agora é meia-noite e 15."
    assert frase_hora(datetime(2026, 12, 17, 1, 5, tzinfo=TZ)) == "Agora é 1:05."
    assert frase_hora(datetime(2026, 12, 17, 19, 2, tzinfo=TZ)) == "Agora são 19:02."
    assert frase_hora(datetime(2026, 12, 17, 23, 0, tzinfo=TZ)) == "São 23 horas."


# ---------------------------------------------------------------- lembretes
def fala(texto: str, history: list | None = None) -> str:
    r = asyncio.run(router.route(texto, history or [], {}))
    assert r.kind == "local", (texto, r.kind)
    return r.reply or ""


def test_lembrete_no_passado_nao_toca_na_hora() -> None:
    dados.gravar("lembretes.json", [])
    agora = lembretes.now()
    if agora.hour == 0 and agora.minute < 2:
        return   # à meia-noite em ponto não há "hoje" no passado
    h = agora.hour - 1
    if h >= 12:
        texto = f"me lembra hoje às {h}h de tomar remédio"
    elif h >= 1:
        texto = f"me lembra hoje às {h} da manhã de tomar remédio"
    else:
        texto = "me lembra hoje à meia-noite de tomar remédio"
    r = fala(texto)
    assert lembretes.vencidos() == [] and lembretes.todos() == [], (texto, r, lembretes.todos())
    assert "já passou" in r, r


def test_lembrete_atrasado_fala_direito() -> None:
    base = datetime(2026, 12, 17, 18, 0, tzinfo=TZ)
    item = {"id": "x", "texto": "comprar pão", "quando": int(base.timestamp() * 1000)}
    agora_ms = int(base.timestamp() * 1000) + 30 * 60 * 1000
    f = lembretes.frase_entrega(item, agora_ms, agora=datetime(2026, 12, 17, 18, 30, tzinfo=TZ))
    assert f == "Lembrete das 18 horas: comprar pão.", f
    meio = {**item, "quando": int(datetime(2026, 12, 17, 12, 0, tzinfo=TZ).timestamp() * 1000)}
    f = lembretes.frase_entrega(meio, agora_ms, agora=datetime(2026, 12, 17, 18, 30, tzinfo=TZ))
    assert f == "Lembrete do meio-dia: comprar pão.", f
    ontem = {**item, "quando": int(datetime(2026, 12, 16, 21, 15, tzinfo=TZ).timestamp() * 1000)}
    f = lembretes.frase_entrega(ontem, agora_ms, agora=datetime(2026, 12, 17, 18, 30, tzinfo=TZ))
    assert f == "Lembrete de ontem às 21:15: comprar pão.", f


# ---------------------------------------------------------------- arquivos estragados em .kora/
def test_arquivos_estragados_nao_derrubam() -> None:
    c = TestClient(server.app, base_url="http://localhost")
    for conteudo in ('{"oops": 1}', '["x", 3]', '[{"id": "a"}]', "não é json"):
        dados.caminho("lembretes.json").write_text(conteudo)
        r = c.get("/api/health")
        assert r.status_code == 200, (conteudo, r.status_code)
        assert r.json()["lembretes"] == []
        assert "problema" not in fala("quais são meus lembretes"), conteudo
    dados.caminho("listas.json").write_text("[1, 2]")
    assert fala("o que tem na lista") == "A lista de compras está vazia."
    dados.gravar("lembretes.json", [])
    dados.gravar("listas.json", {})


# ---------------------------------------------------------------- áudio estranho
def wav(rate: int = 16000, frames: int = 1600) -> bytes:
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * frames)
    return b.getvalue()


def test_wav_com_taxa_zero_e_recusado() -> None:
    ruim = bytearray(wav())
    ruim[24:28] = (0).to_bytes(4, "little")   # sample rate = 0 no cabeçalho
    try:
        stt.check_wav(bytes(ruim))
    except stt.STTError:
        pass
    else:
        raise AssertionError("aceitou WAV com taxa 0")


# ---------------------------------------------------------------- entrada vazia, sem chave, sem internet
def eventos(c: TestClient, texto: str) -> list[dict]:
    r = c.post("/api/kora", json={"text": texto, "tts": "browser"})
    assert r.status_code == 200, r.text
    return [json.loads(x) for x in r.text.splitlines() if x.strip()]


def test_texto_vazio_ou_so_kora_pede_de_novo() -> None:
    c = TestClient(server.app, base_url="http://localhost")
    for texto in ("   ", "Kora", "Kora,", "..."):
        ev = eventos(c, texto)
        assert ev[-1]["t"] == "done", ev
        assert ev[-1]["reply"] == server.FALLBACK_EMPTY, (texto, ev)
        assert not any(e["t"] == "error" for e in ev), (texto, ev)


def test_sem_chave_da_ia_fala_frase_curta() -> None:
    c = TestClient(server.app, base_url="http://localhost")
    ev = eventos(c, "qual a capital da França")
    reply = ev[-1]["reply"]
    assert reply == server.SEM_CHAVE, reply
    assert "OPENROUTER" not in reply and ".env" not in reply


def test_sem_internet_fala_frase_curta() -> None:
    import httpx
    from kora import llm

    def sem_rede(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("sem rede", request=req)

    antigo_http, antiga_chave = llm.http, config.OPENROUTER_API_KEY
    llm.http = httpx.AsyncClient(transport=httpx.MockTransport(sem_rede))
    config.OPENROUTER_API_KEY = "chave-falsa"
    try:
        c = TestClient(server.app, base_url="http://localhost")
        ev = eventos(c, "me conta uma curiosidade")
        assert ev[-1]["reply"] == server.SEM_INTERNET, ev
    finally:
        llm.http, config.OPENROUTER_API_KEY = antigo_http, antiga_chave


def test_tools_json_e_mcp_estragados_nao_impedem_de_ligar() -> None:
    """Um tools.json ou mcp_servers.json com formato errado não pode derrubar o servidor na
    hora de ligar (o kora.sh ficaria religando sem parar)."""
    from kora.integrations import mcp_bridge, webhooks
    antigo_tools, antigo_mcp = config.TOOLS_FILE, config.MCP_FILE
    pasta = Path(tempfile.mkdtemp(prefix="kora-tools-"))
    try:
        for conteudo in ('[1, 2]', '{"tools": [{"description": "sem nome"}, 3, {"name": "ok_tool"}]}',
                         '{"tools": {"a": 1}}', '{"tools": [{"name": "x", "url": 5, "keywords": "abc"}]}'):
            config.TOOLS_FILE = pasta / "tools.json"
            config.TOOLS_FILE.write_text(conteudo)
            webhooks.register()
        assert "ok_tool" in __import__("kora.registry", fromlist=["registry"]).registry.tools
        for conteudo in ('[1]', '{"servers": [1, 2]}', '{"servers": {"a": 3}}'):
            config.MCP_FILE = pasta / "mcp_servers.json"
            config.MCP_FILE.write_text(conteudo)
            asyncio.run(mcp_bridge.start())
            asyncio.run(mcp_bridge.stop())
    finally:
        config.TOOLS_FILE, config.MCP_FILE = antigo_tools, antigo_mcp


def test_logo_depois_de_ligar_o_computador_a_casa_carrega() -> None:
    """time.monotonic() conta desde que o computador ligou: na caixinha recém-ligada ele é pequeno.
    "Última leitura = 0" não pode parecer "acabei de ler" (a casa ficava 5 min sem aparelhos)."""
    import time as _time

    import httpx
    from kora.integrations import homeassistant
    estados = [{"entity_id": "light.sala", "state": "off", "attributes": {"friendly_name": "Luz da sala"}}]
    original = _time.monotonic
    _time.monotonic = lambda: 12.0          # o computador ligou há 12 segundos
    try:
        h = homeassistant.HomeAssistant()
        chamadas = []

        def casa(req: httpx.Request) -> httpx.Response:
            chamadas.append(req)
            if len(chamadas) == 1:            # a casa ainda estava ligando quando a Kora subiu
                raise httpx.ConnectError("sem resposta", request=req)
            return httpx.Response(200, json=estados)
        h.transporte = httpx.MockTransport(casa)
        asyncio.run(h.configurar("http://casa.local:8123", "token-falso"))
        asyncio.run(h.refresh())              # tenta de novo no próximo pedido
        assert "light.sala" in h.entities, h.entities
    finally:
        _time.monotonic = original


def test_horas_que_nao_existem_e_daqui_a_zero() -> None:
    base = datetime(2026, 12, 17, 10, 0, tzinfo=TZ)
    assert quando("daqui a 0 minutos", base) is None          # não é "à 0 hora" (meia-noite)
    assert quando("às 24 horas", base) == (18, 0, 0)          # 24 horas é meia-noite
    assert quando("às 25 horas", base) is None
    dados.gravar("lembretes.json", [])
    r = fala("me lembra daqui a 0 minutos de beber água")
    assert "meia-noite" not in r and lembretes.todos() == [], (r, lembretes.todos())
    r = fala("me lembra às 25 horas de dormir")
    assert r == "Esse horário não existe. Quando eu te lembro de dormir?", r
    r2 = fala("às 22 horas", [{"role": "assistant", "content": r}])
    assert r2.startswith("Vou te lembrar de dormir "), r2
    r = fala("alarme às 7 e 70")
    assert r == "Esse horário não existe. Para que horas é o alarme?", r
    dados.gravar("lembretes.json", [])


def test_datas_ditas_de_outros_jeitos() -> None:
    from datetime import timedelta

    from kora.text import data_extenso
    hoje = lembretes.now()
    r = fala("que dia da semana foi 7 de outubro de 1999")
    assert r == "7 de outubro de 1999 caiu numa quinta-feira.", r
    r = fala("que dia da semana cai 31 de fevereiro")
    assert r == "Essa data não existe.", r
    r = fala("que dia da semana cai 29 de fevereiro")
    assert r.startswith("29 de fevereiro de 2028 cai numa ") or "2028" in r or hoje.year % 4 == 0, r
    r = fala("que dia é amanhã")
    assert r == f"Amanhã é {data_extenso(hoje + timedelta(days=1))}.", r
    r = fala("que dia foi ontem")
    assert r == f"Ontem foi {data_extenso(hoje - timedelta(days=1))}.", r
    r = fala("que dia da semana é amanhã")
    assert r == f"Amanhã é {data_extenso(hoje + timedelta(days=1)).split(',')[0]}.", r


def test_conversao_sorteio_e_nome_do_timer() -> None:
    assert fala("quanto é 5 libras em quilos") == "5 libras são 2,27 quilos."
    assert fala("quanto é 10 milhas em quilômetros") == "10 milhas são 16,09 quilômetros."
    assert fala("quantos centímetros tem um metro") == "1 metro tem 100 centímetros."
    assert fala("quantas libras tem 2 quilos") == "2 quilos tem 4,41 libras."
    for _ in range(10):
        r = fala("sorteia um nome entre ana, bruno e carlos")
        assert r in ("Ana.", "Bruno.", "Carlos."), r
    r = asyncio.run(router.route("timer de 5 minutos para o arroz", [], {}))
    assert r.acoes and r.acoes[0]["nome"] == "arroz", r


def test_lembrete_no_dia_do_mes() -> None:
    dados.gravar("lembretes.json", [])
    hoje = lembretes.now()
    import calendar
    alvo = hoje.day + 10 if hoje.day + 10 <= calendar.monthrange(hoje.year, hoje.month)[1] else 5
    r = fala(f"me lembra no dia {alvo} às 10 de comprar presente")
    assert r.startswith("Vou te lembrar de comprar presente "), r
    item = lembretes.todos()[0]
    q = datetime.fromtimestamp(item["quando"] / 1000, TZ)
    assert (q.day, q.hour) == (alvo, 10) and q > hoje, q
    assert "/" not in r, r
    r = fala("me lembra no dia 30 de fevereiro às 9 de pagar")
    assert "30 de fevereiro" not in r or "não existe" in r, r
    dados.gravar("lembretes.json", [])


def test_lembrete_com_dia_e_sem_hora_pergunta_a_hora() -> None:
    dados.gravar("lembretes.json", [])
    r = fala("me lembra amanhã de ligar pro médico")
    assert r == "A que horas amanhã eu te lembro de ligar pro médico?", r
    r2 = fala("às 9", [{"role": "assistant", "content": r}])
    assert r2 == "Vou te lembrar de ligar pro médico amanhã às 9 horas.", r2
    dados.gravar("lembretes.json", [])


def test_dia_de_hoje_com_hora_da_manha_que_passou_vira_noite() -> None:
    from kora.skills.numeros import horario
    agora = datetime(2026, 12, 18, 10, 0, tzinfo=TZ)
    q, _ = horario("me lembra no dia 18 às 9 de pagar", agora)
    assert (q.month, q.day, q.hour) == (12, 18, 21), q          # como "hoje às 9": é de noite
    q, _ = horario("me lembra dia 18 de dezembro às 9 de pagar", agora)
    assert (q.month, q.day, q.hour) == (12, 18, 21), q
    q, _ = horario("me lembra no dia 18 às 9 da manhã de pagar", agora)
    assert (q.year, q.month, q.day, q.hour) == (2027, 1, 18, 9), q   # disse "da manhã": próximo mês
    q, _ = horario("me lembra no dia 18 às 11 de pagar", agora)
    assert (q.month, q.day, q.hour) == (12, 18, 11), q


def test_kora_sh_tenta_instalar_de_novo_se_falhou() -> None:
    """Se o pip falhar na primeira vez (sem internet), o kora.sh tenta de novo antes de religar,
    em vez de ficar religando um servidor que nunca liga."""
    import re
    import shutil
    import subprocess
    bash = shutil.which("bash")
    if not bash:
        return
    texto = (Path(__file__).resolve().parent.parent / "kora.sh").read_text()
    m = re.search(r"^garantir_requisitos\(\) \{\n.*?^\}\n", texto, re.S | re.M)
    assert m, "kora.sh precisa da função garantir_requisitos"
    pasta = Path(tempfile.mkdtemp(prefix="kora-sh-"))
    try:
        (pasta / ".venv/bin").mkdir(parents=True)
        (pasta / "requirements.txt").write_text("fastapi\n")
        pip = pasta / ".venv/bin/pip"
        # pip de mentira: falha na 1ª vez, funciona na 2ª
        pip.write_text('#!/bin/sh\nif [ -f falhou ]; then echo ok >> instalou; exit 0; fi\ntouch falhou; exit 1\n')
        pip.chmod(0o755)
        roda = m.group(0) + "garantir_requisitos; echo r1=$?; garantir_requisitos; echo r2=$?; garantir_requisitos; echo r3=$?\n"
        out = subprocess.run([bash, "-c", roda], cwd=pasta, capture_output=True, text=True, timeout=20).stdout
        assert "r1=1" in out and "r2=0" in out and "r3=0" in out, out
        assert (pasta / "instalou").read_text().count("ok") == 1, "não reinstala o que já instalou"
    finally:
        shutil.rmtree(pasta, ignore_errors=True)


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
