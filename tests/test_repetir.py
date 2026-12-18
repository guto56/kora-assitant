"""Alarmes e lembretes que se repetem: "alarme de segunda a sexta às 7", "me lembra todo dia às 8 de...".

Rodar:  python tests/test_repetir.py
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["KORA_DADOS"] = tempfile.mkdtemp(prefix="kora-teste-")
for k in ("OPENROUTER_API_KEY", "HA_URL", "HA_TOKEN", "KORA_CIDADE"):
    os.environ[k] = ""
os.environ["KORA_TZ"] = "America/Cuiaba"

from kora import router  # noqa: E402
from kora.skills import lembretes, repeticao, timers  # noqa: E402
from kora.skills.repeticao import dias_do_pedido, falar_dias, proxima, tira_repeticao  # noqa: E402

TZ = ZoneInfo("America/Cuiaba")
AGORA = datetime(2026, 12, 17, 23, 40, tzinfo=TZ)      # quinta à noite


@contextmanager
def congelado():
    """Relógio parado na quinta 23:40 só durante o teste (o pytest roda tudo num processo só)."""
    antes = timers.now, lembretes.now, timers._agora_ms
    timers.now = lembretes.now = lambda: AGORA           # type: ignore[assignment]
    timers._agora_ms = lambda: int(AGORA.timestamp() * 1000)   # o mesmo relógio para os timers da caixinha
    try:
        yield
    finally:
        timers.now, lembretes.now, timers._agora_ms = antes


def rota(text: str, estado: dict | None = None) -> router.Route:
    return asyncio.run(router.route(text, [], estado or {}))


def test_entende_os_dias() -> None:
    casos = {
        "todo dia às 7": (0, 1, 2, 3, 4, 5, 6), "todos os dias": (0, 1, 2, 3, 4, 5, 6), "diariamente": (0, 1, 2, 3, 4, 5, 6),
        "de segunda a sexta": (0, 1, 2, 3, 4), "dias úteis": (0, 1, 2, 3, 4), "dia util": (0, 1, 2, 3, 4),
        "durante a semana": (0, 1, 2, 3, 4), "nos fins de semana": (5, 6), "todo fim de semana": (5, 6),
        "toda segunda e quarta": (0, 2), "todas as terças, quintas e sábados": (1, 3, 5), "aos domingos": (6,),
        "toda sexta feira": (4,), "de sexta a domingo": (4, 5, 6), "de sexta a segunda": (0, 4, 5, 6),
    }
    for frase, dias in casos.items():
        assert dias_do_pedido(frase) == dias, (frase, dias_do_pedido(frase))
    for frase in ("amanhã às 7", "sexta às 7", "no fim de semana", "daqui a 10 minutos", "segunda às 8", "às 7 e meia"):
        assert dias_do_pedido(frase) is None, frase
    assert falar_dias((0, 1, 2, 3, 4)) == "de segunda a sexta"
    assert falar_dias((5,)) == "todo sábado" and falar_dias((1, 3)) == "toda terça e quinta"
    assert tira_repeticao("alarme todo dia às 7") == "alarme as 7"


def test_proxima() -> None:
    sexta7 = datetime(2026, 12, 18, 7, 0, tzinfo=TZ)
    assert proxima(7, 0, (0, 1, 2, 3, 4), AGORA) == sexta7                         # amanhã (sexta)
    assert proxima(7, 0, (0, 1, 2, 3, 4), sexta7) == datetime(2026, 12, 21, 7, 0, tzinfo=TZ)   # depois: segunda
    assert proxima(9, 0, (5, 6), AGORA) == datetime(2026, 12, 19, 9, 0, tzinfo=TZ)
    assert proxima(23, 50, repeticao.TODOS, AGORA) == AGORA.replace(minute=50)      # ainda hoje


def test_alarme_que_repete() -> None:
    with congelado():
        r = rota("Kora, alarme de segunda a sexta às 7")
        assert r.reply == "Alarme de segunda a sexta às 7 horas, a partir de amanhã.", r.reply
        a = r.acoes[0]
        assert a["tipo"] == "timer" and a["alarme"] and a["repetir"] == [0, 1, 2, 3, 4] and a["nome"] == "dias úteis", a
        assert a["fim"] == int(datetime(2026, 12, 18, 7, 0, tzinfo=TZ).timestamp() * 1000)
        r = rota("me acorda todo dia às 6 e meia")
        assert r.reply == "Alarme todos os dias às 6:30, a partir de amanhã." and r.acoes[0]["repetir"] == [0, 1, 2, 3, 4, 5, 6]
        r = rota("alarme toda segunda e quarta às 8")
        assert r.reply == "Alarme toda segunda e quarta às 8 horas, a partir de segunda.", r.reply
        assert rota("alarme aos sábados às 10").acoes[0]["repetir"] == [5]
        assert rota("despertador nos fins de semana às 9").reply == "Alarme nos fins de semana às 9 horas, a partir de sábado."
        assert rota("alarme todo dia").reply == timers.PERGUNTA_ALARME
        # uma vez só continua igual
        r = rota("alarme amanhã às 7")
        assert r.reply == "Alarme para amanhã às 7 horas." and "repetir" not in r.acoes[0], r.acoes


def test_cancelar_e_consultar_alarme_que_repete() -> None:
    with congelado():
        fim = int((AGORA + timedelta(hours=7, minutes=20)).timestamp() * 1000)
        est = {"timers": [{"id": "u1", "nome": "dias úteis", "alarme": True, "fim": fim, "repetir": [0, 1, 2, 3, 4]},
                          {"id": "x2", "nome": "", "alarme": True, "fim": fim + 3600_000}]}
        r = rota("cancela o alarme dos dias úteis", est)
        assert r.acoes == [{"tipo": "cancelar_timer", "ids": ["u1"]}], r.acoes
        r = rota("desativa o alarme de segunda a sexta", est)
        assert r.acoes == [{"tipo": "cancelar_timer", "ids": ["u1"]}], r.acoes


def test_lembrete_que_repete() -> None:
    with congelado():
        lembretes._gravar([])
        r = rota("me lembra todo dia às 8 de tomar o remédio")
        assert r.reply == "Vou te lembrar de tomar o remédio todos os dias às 8 horas, a partir de amanhã.", r.reply
        r = rota("me lembra toda terça às 19h de colocar o lixo pra fora")
        assert r.reply == "Vou te lembrar de colocar o lixo pra fora toda terça às 19 horas, a partir de terça.", r.reply
        r = rota("quais são meus lembretes")
        assert r.reply == ("Você tem 2 lembretes: tomar o remédio, todos os dias às 8 horas; "
                           "colocar o lixo pra fora, toda terça às 19 horas."), r.reply
        item = next(i for i in lembretes.todos() if i["texto"] == "tomar o remédio")
        assert item["repetir"] == [0, 1, 2, 3, 4, 5, 6]
        # deu a hora: fala e fica marcado para o dia seguinte
        entregue = lembretes.entregar(item["id"])
        assert entregue and entregue["texto"] == "tomar o remédio"
        depois = next(i for i in lembretes.todos() if i["id"] == item["id"])
        assert depois["quando"] == item["quando"] + 24 * 3600 * 1000, (depois["quando"], item["quando"])
        # lembrete de uma vez só some depois de tocar
        rota("me lembra amanhã às 9 de ligar pro médico")
        medico = next(i for i in lembretes.todos() if "médico" in i["texto"])
        lembretes.entregar(medico["id"])
        assert all(i["id"] != medico["id"] for i in lembretes.todos())
        # cancelar tira de vez
        r = rota("cancela o lembrete do remédio")
        assert r.reply == "Apaguei o lembrete de tomar o remédio." and all("remédio" not in i["texto"] for i in lembretes.todos())
        lembretes._gravar([])


def test_lembrete_repete_com_arquivo_estragado() -> None:
    lembretes._gravar([{"id": "z", "texto": "teste", "quando": 1, "repetir": ["x", 9, None]}])
    assert lembretes.entregar("z") is not None and lembretes.todos() == []   # repetição inválida: vira uma vez só
    lembretes._gravar([])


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
