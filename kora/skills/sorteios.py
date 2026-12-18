"""Sorteios e brincadeiras rápidas, como a Alexa: cara ou coroa, rolar dado, número aleatório,
sortear entre nomes ou opções e pedra, papel e tesoura. Tudo aqui mesmo, sem IA."""
from __future__ import annotations

import random
import re

from ..text import norm
from . import Ctx, Resposta, Skill
from .contas import prepara

_rng = random.SystemRandom()   # os testes trocam por um random.Random(semente)

_MOEDA = re.compile(r"\b(cara ou coroa|coroa ou cara|(joga|jogar|joga ai|lanca|lancar|tira|tirar|gira|girar) "
                    r"(uma |1 |a )?moeda)\b")
_DADO = re.compile(r"\b(?:rola|rolar|role|joga|jogar|jogue|lanca|lancar|lance|tira|tirar|sorteia)\b"
                   r"(?: (?:um|o|uns|os|(?P<qtd>\d+)))? dados?\b(?: de (?P<lados>\d+) lados)?|\bdado de (?P<lados2>\d+) lados\b")
_NUMERO = re.compile(r"\b(numero aleatorio|numero (?:de|entre) \d+ (?:a|e|ate) \d+|numero ate \d+|(?:escolhe|escolha|sorteia|sorteie|fala|diz|pensa em|"
                     r"pense em|me da|me de|gera|gere) (?:um|1) numero(?! d[eoa]s?\b))\b")
_INTERVALO = re.compile(r"\b(?:de|entre) (\d+) (?:a|e|ate) (\d+)\b|\bate (\d+)\b")
_SORTEIA = re.compile(r"^(?:(?:kora|por favor|ei) )*(?:sorteia|sorteie|sortear|faz um sorteio|faca um sorteio|escolhe|"
                      r"escolha|decide|decida|me ajuda a escolher|me ajuda a decidir)"
                      r"(?: (?:um nome|1 nome|o nome|uma|um|1|alguem|algo|quem|qual))?(?: (?:entre|dentre|de))? (.+)$")
_PPT = re.compile(r"\bpedra (?:e |,)?papel (?:e |ou )?tesoura\b|\bjokenpo\b")
_SEP = re.compile(r"\s*,\s*|\s+(?:ou|e)\s+")
_JOGADA = re.compile(r"\b(?:eu (?:escolho|jogo|vou de|tiro|fico com)|vou de|escolho) (pedra|papel|tesoura)\b")
_VENCE = {"pedra": "tesoura", "tesoura": "papel", "papel": "pedra"}


def _moeda() -> str:
    return f"Deu {_rng.choice(['cara', 'coroa'])}."


def _dado(qtd: int, lados: int) -> str:
    qtd = max(1, min(qtd, 10))
    lados = max(2, min(lados, 1000))
    tiros = [_rng.randint(1, lados) for _ in range(qtd)]
    nome = "" if lados == 6 else f" de {lados} lados"
    if qtd == 1:
        return f"Deu {tiros[0]}." if not nome else f"No dado{nome} deu {tiros[0]}."
    lista = ", ".join(map(str, tiros[:-1])) + f" e {tiros[-1]}"
    return f"Deu {lista}. Total {sum(tiros)}."


def _numero(t: str) -> str:
    a, b = 1, 10
    m = _INTERVALO.search(t)
    if m:
        if m.group(3):
            b = int(m.group(3))
        else:
            a, b = int(m.group(1)), int(m.group(2))
    if a > b:
        a, b = b, a
    if b - a > 10**9:
        b = a + 10**9
    return f"{_rng.randint(a, b)}."


def _como_falou(trecho: str, original: str) -> str:
    """Devolve acentos e maiúsculas de cada palavra como a pessoa escreveu ('joao' -> 'João')."""
    mapa: dict[str, str] = {}
    for w in re.findall(r"[^\W_]+", original):
        mapa.setdefault(norm(w), w)
    return " ".join(mapa.get(w, w) for w in trecho.split())


def _opcoes(trecho: str, original: str) -> list[str]:
    trecho = re.sub(r"\b(por favor|pra mim|pra gente|ai)\b", "", trecho).strip()
    itens = [_como_falou(x.strip(), original) for x in _SEP.split(trecho) if x.strip()]
    itens = [re.sub(r"^(o|a|os|as) ", "", i) for i in itens]
    vistos: list[str] = []
    for i in itens:
        if i and i not in vistos:
            vistos.append(i)
    return vistos


def _ppt(t: str) -> str:
    minha = _rng.choice(["pedra", "papel", "tesoura"])
    m = _JOGADA.search(t)
    if not m:
        return f"Eu escolho {minha}!"
    sua = m.group(1)
    if sua == minha:
        return f"Eu escolhi {minha} também. Empate!"
    if _VENCE[sua] == minha:
        return f"Eu escolhi {minha}. Você ganhou!"
    return f"Eu escolhi {minha}. Ganhei!"


class Sorteios(Skill):
    id = "sorteios"
    nome = "Sorteios e brincadeiras"
    descricao = "Cara ou coroa, rolar dado, número aleatório, sortear entre nomes e pedra, papel e tesoura."
    exemplos = ["Kora, cara ou coroa", "Kora, rola um dado", "Kora, rola dois dados", "Kora, escolhe um número de 1 a 100",
                "Kora, sorteia entre João, Maria e Pedro", "Kora, pedra, papel e tesoura"]
    ordem = 67

    def _entende(self, ctx: Ctx) -> str | None:
        t = prepara(ctx.text.replace(",", " e "))   # "João, Maria e Pedro": a vírgula separa as opções
        if _MOEDA.search(t):
            return _moeda()
        if _PPT.search(t):
            return _ppt(t)
        m = _DADO.search(t)
        if m:
            qtd = int(m.group("qtd") or 1)
            lados = int(m.group("lados") or m.group("lados2") or 6)
            return _dado(qtd, lados)
        if _NUMERO.search(t):
            return _numero(t)
        m = _SORTEIA.match(t)
        if m:
            itens = _opcoes(m.group(1), ctx.text)
            if len(itens) >= 2:
                x = _rng.choice(itens)
                return x[:1].upper() + x[1:] + "."
        return None

    def reconhece(self, ctx: Ctx) -> bool:
        t = prepara(ctx.text.replace(",", " e "))
        if _MOEDA.search(t) or _PPT.search(t) or _DADO.search(t) or _NUMERO.search(t):
            return True
        m = _SORTEIA.match(t)
        return bool(m and len(_opcoes(m.group(1), ctx.text)) >= 2)

    async def responder(self, ctx: Ctx) -> Resposta | None:
        r = self._entende(ctx)
        return Resposta(r) if r else None

    def status(self):
        return {"pronta": True, "texto": "funciona sem internet"}


SKILL = Sorteios()
