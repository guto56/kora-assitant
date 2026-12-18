"""Alarmes e lembretes que se repetem, como na Alexa: "todo dia", "dias úteis", "toda segunda e quarta",
"de segunda a sexta", "nos fins de semana".

Os dias vão como números do Python: 0 = segunda ... 6 = domingo.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta

from ..text import norm

TODOS = (0, 1, 2, 3, 4, 5, 6)
UTEIS = (0, 1, 2, 3, 4)
FIM_DE_SEMANA = (5, 6)
_DIAS = {"segunda": 0, "terca": 1, "quarta": 2, "quinta": 3, "sexta": 4, "sabado": 5, "domingo": 6}
_NOMES = ["segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo"]
_DIA = r"(segunda|terca|quarta|quinta|sexta|sabado|domingo)s?(?: feiras?)?"

_TODO_DIA = re.compile(r"\b(todo dia|todos os dias|todo santo dia|diariamente|toda manha|todas as manhas|"
                       r"toda noite|todas as noites|toda tarde|todas as tardes|cada dia)\b")
_UTEIS = re.compile(r"\b(dias? uteis|dia util|durante a semana|dias? de semana|todo dia de semana)\b")
_FDS = re.compile(r"\b(?:todo|todos os|nos|aos|em todo|todo o)? ?(?:fim de semana|fins de semana|finais de semana|"
                  r"final de semana)\b")
_FDS_REPETE = re.compile(r"\b(todo|todos os|nos|aos|em todo) (fim de semana|fins de semana|finais de semana|final de semana)\b|"
                         r"\b(fins de semana|finais de semana)\b")
_INTERVALO = re.compile(rf"\b(?:de|da) {_DIA} (?:a|ate) {_DIA}\b")
_TODA = re.compile(rf"\b(?:toda|todo|todas as|todos os|as|nas|aos|nos|sempre (?:as|nas|na|no)) {_DIA}((?:,? (?:e |,)?{_DIA})*)")
_PLURAL = re.compile(r"\b(segundas|tercas|quartas|quintas|sextas|sabados|domingos)\b")


def dias_do_pedido(t: str) -> tuple[int, ...] | None:
    """Os dias em que o pedido se repete, ou None se é uma vez só."""
    t = norm(t)
    if _TODO_DIA.search(t):
        return TODOS
    m = _INTERVALO.search(t)
    if m:
        a, b = _DIAS[m.group(1)], _DIAS[m.group(2)]
        return tuple(sorted({(a + i) % 7 for i in range((b - a) % 7 + 1)}))
    if _UTEIS.search(t):
        return UTEIS
    if _FDS_REPETE.search(t):
        return FIM_DE_SEMANA
    m = _TODA.search(t)
    if m or _PLURAL.search(t):
        trecho = t[m.start():] if m else t
        dias = {_DIAS[d] for d in re.findall(_DIA, trecho)}
        if dias:
            return tuple(sorted(dias))
    return None


def tira_repeticao(t: str) -> str:
    """O texto sem as palavras de repetição (para achar a hora e o assunto do lembrete)."""
    s = norm(t)
    for rx in (_TODO_DIA, _INTERVALO, _UTEIS, _FDS, _TODA, _PLURAL):
        s = rx.sub(" ", s)
    s = re.sub(r"\b(de|da|nos|nas|aos|toda|todo|todos|todas) *$", "", re.sub(r"\s+", " ", s).strip())
    return re.sub(r"\s+", " ", s).strip()


def falar_dias(dias: tuple[int, ...]) -> str:
    """(0..6) -> 'todos os dias'; (0..4) -> 'de segunda a sexta'; (0, 2) -> 'toda segunda e quarta'."""
    dias = tuple(sorted(set(dias)))
    if dias == TODOS:
        return "todos os dias"
    if dias == UTEIS:
        return "de segunda a sexta"
    if dias == FIM_DE_SEMANA:
        return "nos fins de semana"
    nomes = [_NOMES[d] for d in dias]
    lista = nomes[0] if len(nomes) == 1 else ", ".join(nomes[:-1]) + " e " + nomes[-1]
    return ("todo " if dias[0] >= 5 else "toda ") + lista


def nome_curto(dias: tuple[int, ...]) -> str:
    """Nome que aparece na tela e serve para cancelar: 'dias úteis', 'todo dia', 'segunda e quarta'."""
    dias = tuple(sorted(set(dias)))
    if dias == TODOS:
        return "todo dia"
    if dias == UTEIS:
        return "dias úteis"
    if dias == FIM_DE_SEMANA:
        return "fim de semana"
    nomes = [_NOMES[d] for d in dias]
    return nomes[0] if len(nomes) == 1 else ", ".join(nomes[:-1]) + " e " + nomes[-1]


def proxima(hora: int, minuto: int, dias: tuple[int, ...], depois: datetime) -> datetime:
    """A próxima vez (estritamente depois de `depois`) num desses dias, nessa hora."""
    base = depois.replace(hour=hora, minute=minuto, second=0, microsecond=0)
    for i in range(8):
        c = base + timedelta(days=i)
        if c > depois and c.weekday() in dias:
            return c
    return base + timedelta(days=7)
