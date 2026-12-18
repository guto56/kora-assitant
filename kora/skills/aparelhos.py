"""Aparelhos: liga, desliga e ajusta por voz o que foi pareado por Matter ou pela conta Tuya.

Comando claro ("acende a luz do quarto", "desliga a tomada da TV", "luz da sala em 30%",
"ar do quarto do pai em 23 graus") roda direto, sem IA. Se o nome não bate com nenhum aparelho
daqui, passa a vez (a skill Casa e a IA tentam depois). As marcas ativadas no menu pelo motor
entram pela skill Casa, como um Home Assistant.
"""
from __future__ import annotations

import difflib
import logging
import re
from typing import Any

from ..aparelhos import Dispositivo, matter, todos, tuya
from ..integrations.homeassistant import OFF_RE, ON_RE, PERCENT_RE, QUERY_RE, VERBS, _gender
from ..text import norm
from . import Ctx, Resposta, Skill

log = logging.getLogger("kora.aparelhos")

PALAVRAS_TIPO = {
    "luz": "luz", "luzes": "luz", "lampada": "luz", "lampadas": "luz", "abajur": "luz", "led": "luz", "fita": "luz",
    "tomada": "tomada", "tomadas": "tomada", "interruptor": "tomada",
    "ar": "ar", "ar condicionado": "ar", "ar-condicionado": "ar",
    "ventilador": "ventilador", "cortina": "cortina", "persiana": "cortina", "fechadura": "fechadura", "tv": "tv",
}
_VAZIAS = {"a", "o", "as", "os", "da", "do", "das", "dos", "de", "na", "no", "em", "pra", "para", "por", "favor",
           "pode", "ai", "agora", "todas", "todos", "toda", "todo"}
_GRAUS = re.compile(r"\b(\d{2})\s*(?:graus|grau|°)")
_TODAS = re.compile(r"\btod[ao]s? as? (luzes|lampadas|tomadas)\b|\btod[ao]s? os? (ares|aparelhos)\b")
_FEMININO_TIPO = {"luz", "tomada", "cortina", "fechadura", "tv"}


def _palavras(t: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9]+", t) if w not in _VAZIAS]


def _tipo_falado(t: str) -> str:
    for p in sorted(PALAVRAS_TIPO, key=len, reverse=True):
        if re.search(rf"\b{re.escape(p)}\b", t):
            return PALAVRAS_TIPO[p]
    return ""


def escolher(frase: str, aparelhos: list[Dispositivo]) -> list[Dispositivo]:
    """Os aparelhos que a frase quer dizer ("a luz do quarto" -> Luz do quarto). Vazio se nenhum
    bate com segurança. "todas as luzes" -> todas."""
    t = norm(frase)
    tipo = _tipo_falado(t)
    if _TODAS.search(t):
        return [d for d in aparelhos if (not tipo or d.tipo == tipo)]
    pedidas = set(_palavras(t))
    if not pedidas:
        return []
    melhor: list[tuple[float, Dispositivo]] = []
    for d in aparelhos:
        nome = set(_palavras(norm(d.nome)))
        if not nome:
            continue
        comuns = pedidas & nome
        nota = len(comuns) / max(len(pedidas), 1)
        nota = max(nota, difflib.SequenceMatcher(None, " ".join(sorted(pedidas)), " ".join(sorted(nome))).ratio() * 0.9)
        if tipo and d.tipo == tipo:
            nota += 0.15
        elif tipo and d.tipo != tipo and not comuns - set(PALAVRAS_TIPO):
            nota -= 0.3
        melhor.append((nota, d))
    melhor.sort(key=lambda x: -x[0])
    if melhor and melhor[0][0] >= 0.75 and (len(melhor) == 1 or melhor[0][0] - melhor[1][0] >= 0.1):
        return [melhor[0][1]]
    # só o tipo ("liga o ar") e só existe um aparelho desse tipo
    if tipo and pedidas <= set(PALAVRAS_TIPO) | set(tipo.split()) | {"condicionado"}:
        do_tipo = [d for d in aparelhos if d.tipo == tipo]
        if len(do_tipo) == 1:
            return do_tipo
    return []


def _verbo(d: Dispositivo, acao: str) -> str:
    tabela = VERBS["light"] if d.tipo == "luz" else VERBS["default"]
    palavra = tabela.get(acao, "ligado")
    return _gender(palavra, d.nome)


def _origem(d: Dispositivo) -> Any:
    return matter.servidor if d.origem == "matter" else tuya.conta


class Aparelhos(Skill):
    id = "aparelhos"
    nome = "Aparelhos (Matter e Smart Life)"
    descricao = ("Liga, desliga e ajusta por voz o que você pareou por Matter ou conectou pela conta Smart Life / Tuya, "
                 "na sua casa ou em outra.")
    exemplos = ["Kora, acende a luz do quarto", "Kora, desliga a tomada da cafeteira", "Kora, luz da sala em 30%",
                "Kora, liga o ar do quarto do pai", "Kora, ar do escritório em 23 graus", "Kora, a luz da varanda está acesa?"]
    ordem = 79   # antes da Casa (80): se o nome não for daqui, passa a vez

    async def _lista(self) -> list[Dispositivo]:
        if tuya.conta.conectada():
            try:
                await tuya.conta.atualizar()
            except Exception as exc:
                log.warning("tuya: %s", exc)
        return todos()

    def reconhece(self, ctx: Ctx) -> bool:
        t = ctx.t
        if not (ON_RE.match(t) or OFF_RE.match(t) or QUERY_RE.search(t)):
            return False
        return bool(escolher(t, todos()))

    async def responder(self, ctx: Ctx) -> Resposta | None:
        t = ctx.t
        liga, desliga, pergunta = ON_RE.match(t), OFF_RE.match(t), QUERY_RE.search(t)
        pct, graus = PERCENT_RE.search(t), _GRAUS.search(t)
        if not (liga or desliga or pergunta or pct or graus):
            return None
        lista = [d for d in await self._lista()]
        if not lista:
            return None
        resto = (liga or desliga).group(2) if (liga or desliga) else t
        for achado in (pergunta, pct, graus):   # "está acesa", "30%", "23 graus" não fazem parte do nome
            if achado:
                resto = resto.replace(achado.group(0), " ")
        alvo = escolher(resto, lista)
        if not alvo:
            return None
        try:
            if pergunta and not (liga or desliga):
                return Resposta(self._estado(alvo))
            if graus and alvo[0].tipo == "ar":
                g = int(graus.group(1))
                if not 16 <= g <= 30:
                    return Resposta("Dá pra colocar o ar entre 16 e 30 graus.")
                for d in alvo:
                    await _origem(d).temperatura(d, g)
                return Resposta(f"{alvo[0].nome} em {g} graus." if len(alvo) == 1 else f"Ar em {g} graus.")
            if pct and all(d.tipo == "luz" for d in alvo):
                p = max(1, min(100, int(pct.group(1))))
                for d in alvo:
                    await _origem(d).brilho(d, p)
                return Resposta(f"{alvo[0].nome} em {p}%." if len(alvo) == 1 else f"Luzes em {p}%.")
            if not (liga or desliga):
                return None
            ligar = bool(liga)
            off = [d for d in alvo if not d.online]
            for d in alvo:
                if d.online:
                    await _origem(d).ligar(d, ligar)
            if len(alvo) == 1:
                if off:
                    return Resposta(f"{alvo[0].nome} está desconectado agora.")
                return Resposta(f"{alvo[0].nome} {_verbo(alvo[0], 'on' if ligar else 'off')}.")
            frase = f"{'Liguei' if ligar else 'Desliguei'} {len(alvo) - len(off)} aparelhos."
            return Resposta(frase + (f" {len(off)} estão desconectados." if off else ""))
        except Exception as exc:
            log.warning("aparelhos: %s", exc)
            return Resposta(f"Não consegui falar com {alvo[0].nome if len(alvo) == 1 else 'os aparelhos'} agora.")

    @staticmethod
    def _estado(alvo: list[Dispositivo]) -> str:
        partes = []
        for d in alvo[:5]:
            if not d.online:
                partes.append(f"{d.nome} está desconectado")
            elif d.ligado is None:
                partes.append(f"Não sei se {d.nome} está ligado")
            else:
                partes.append(f"{d.nome} está {_verbo(d, 'on' if d.ligado else 'off')}")
        return ". ".join(partes) + "."

    def status(self) -> dict[str, Any]:
        n = len(todos())
        if not n:
            return {"pronta": False, "texto": "Nenhum aparelho ainda. Ative Matter ou Smart Life em Aparelhos da casa."}
        return {"pronta": True, "texto": f"{n} aparelho{'s' if n != 1 else ''} conectado{'s' if n != 1 else ''}."}


SKILL = Aparelhos()
