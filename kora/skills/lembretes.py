"""Lembretes: "me lembra às 18h de comprar pão", "daqui a 20 minutos me lembra de tirar o bolo",
"me lembra todo dia às 8 de tomar o remédio" (os que repetem voltam para o próximo dia marcado depois de tocar).

Ficam guardados no servidor (.kora/lembretes.json), então sobrevivem a desligar e ligar.
A caixinha pergunta pelos vencidos junto com o /api/health (a cada 3 s) e, quando dá a hora,
toca um aviso e fala o lembrete (POST /api/lembretes/{id}/tocar).
"""
from __future__ import annotations

import re
import time
import uuid
from datetime import datetime
from typing import Any

from .. import config, dados
from ..text import now
from . import Ctx, Resposta, Skill, restaura
from .numeros import (data_invalida, dia_sem_hora, falar_quando, horario, horario_invalido, onde_esta_a_hora,
                      texto_preparado)
from .repeticao import dias_do_pedido, falar_dias, proxima, tira_repeticao

ARQUIVO = "lembretes.json"
ATRASO_S = 600          # tocou mais de 10 min depois da hora (servidor ou página desligados): diz a hora certa

PERGUNTA_O_QUE = "Do que eu te lembro?"
JA_PASSOU = "Esse horário já passou."
NAO_EXISTE = "Esse horário não existe."
_PERGUNTA_QUANDO = re.compile(r"(?:^|\. )Quando eu te lembro de (.+)\?$")
_PERGUNTA_HORA = re.compile(r"(?:^|\. )A que horas (.+?) eu te lembro de (.+)\?$")   # "A que horas amanhã eu te lembro de…?"

_LEMBRA = re.compile(r"\b(me lembra|me lembre|me lembrar|lembra me|lembre me|lembrete|lembretes|me recorda)\b")
_CONSULTA = re.compile(r"\b(quais (sao )?(os )?(meus )?lembretes|(tem|tenho|ha) (algum |alguns )?lembretes?|"
                       r"(lista|listar|fala|diz|le|me fala|me diz)( os| meus)? lembretes|o que (eu )?tenho (pra|para) lembrar)\b")
_CANCELA = re.compile(r"\b(cancela|cancelar|cancele|apaga|apagar|apague|remove|remover|tira|tirar|exclui|excluir|esquece|"
                      r"esqueca|desmarca)\b( o| os| a| meu| meus| todos os| todos)? lembretes?\b(.*)$")
_TODOS = re.compile(r"\b(todos|tudo)\b")
_GATILHO = re.compile(
    r"^(?:(?:por favor|kora|ei) )*(?:(?:cria|crie|criar|faz|faca|fazer|coloca|coloque|poe|bota|adiciona|adicione|marca|marque)"
    r"(?: um| 1| o)? lembrete|me lembra|me lembre|me lembrar|lembra me|lembre me|me recorda|lembrete)"
    r"(?: (?:de|que|para|pra|do|da|dos|das|sobre))?\b")
_PONTAS = re.compile(r"^(?:(?:de|que|para|pra|por favor|e|do|da|me lembra|me lembre)\s+)+|(?:\s+(?:de|que|e|por favor|ta|ok))+$")

_pendente: dict[str, Any] = {}      # "Do que eu te lembro?" depois de "me lembra às 18h"


# ---------------------------------------------------------------- guardar
def _valido(i: Any) -> bool:
    return (isinstance(i, dict) and isinstance(i.get("id"), str) and isinstance(i.get("texto"), str)
            and isinstance(i.get("quando"), (int, float)) and not isinstance(i.get("quando"), bool))


def todos() -> list[dict[str, Any]]:
    """Os lembretes guardados, do mais cedo ao mais tarde. Um arquivo estragado não derruba nada."""
    return sorted((i for i in dados.ler(ARQUIVO, []) if _valido(i)), key=lambda i: i["quando"])


def _gravar(itens: list[dict[str, Any]]) -> None:
    dados.gravar(ARQUIVO, itens)


def criar(texto: str, quando: datetime, dias: tuple[int, ...] | None = None) -> dict[str, Any]:
    item = {"id": uuid.uuid4().hex[:10], "texto": texto, "quando": int(quando.timestamp() * 1000),
            "criado": int(time.time() * 1000)}
    if dias:
        item["repetir"] = list(dias)
    _gravar(todos() + [item])
    return item


def vencidos(agora_ms: int | None = None) -> list[dict[str, Any]]:
    agora_ms = agora_ms if agora_ms is not None else int(time.time() * 1000)
    return [{"id": i["id"], "texto": i["texto"]} for i in todos() if i.get("quando", 0) <= agora_ms]


def _dias(item: dict[str, Any]) -> tuple[int, ...]:
    r = item.get("repetir")
    return tuple(sorted({int(d) for d in r if isinstance(d, int) and 0 <= d <= 6})) if isinstance(r, list) else ()


def entregar(lid: str) -> dict[str, Any] | None:
    """Tira o lembrete da lista e devolve (o que repete fica, marcado para o próximo dia).
    None se já foi entregue (ou não existe)."""
    itens = todos()
    item = next((i for i in itens if i["id"] == lid), None)
    if item:
        resto = [i for i in itens if i["id"] != lid]
        dias = _dias(item)
        if dias:
            q = datetime.fromtimestamp(item["quando"] / 1000, config.tz())
            seguinte = proxima(q.hour, q.minute, dias, max(q, now()))
            resto.append({**item, "quando": int(seguinte.timestamp() * 1000)})
        _gravar(resto)
    return item


def frase_entrega(item: dict[str, Any], agora_ms: int | None = None, agora: datetime | None = None) -> str:
    """"Lembrete: comprar pão." Atrasado (servidor ou caixinha desligados), diz de quando era:
    "Lembrete das 18 horas: …", "Lembrete do meio-dia: …", "Lembrete de ontem às 21:15: …"."""
    agora_ms = agora_ms if agora_ms is not None else int(time.time() * 1000)
    if agora_ms - item["quando"] > ATRASO_S * 1000:
        quando = datetime.fromtimestamp(item["quando"] / 1000, config.tz())
        falado = falar_quando(quando, agora or datetime.fromtimestamp(agora_ms / 1000, config.tz()))
        if falado.startswith("hoje "):
            hora = falado[5:]
            de = re.sub(r"^às ", "das ", re.sub(r"^à ", "da ", re.sub(r"^ao ", "do ", hora)))
            return f"Lembrete {de}: {item['texto']}."
        return f"Lembrete de {falado}: {item['texto']}."
    return f"Lembrete: {item['texto']}."


# ---------------------------------------------------------------- entender
def _texto_do_lembrete(original: str, s: str, spans: list[tuple[int, int]]) -> str:
    for a, b in sorted(spans, reverse=True):
        s = s[:a] + " " + s[b:]
    s = re.sub(r"\s+", " ", s).strip()
    s = _GATILHO.sub("", s).strip()
    s = re.sub(r"\b(me lembra|me lembre|me lembrar)( de| que)?\b", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    for _ in range(3):
        s = _PONTAS.sub("", s).strip()
    return restaura(s, original)


def _quando_falado(item: dict[str, Any], agora: datetime) -> str:
    quando = datetime.fromtimestamp(item["quando"] / 1000, config.tz())
    dias = _dias(item)
    if dias:
        return f"{falar_dias(dias)} {falar_quando(quando, agora).split(' ', 1)[1]}"
    return falar_quando(quando, agora)


def _lista_falada(itens: list[dict[str, Any]]) -> str:
    agora = now()
    return "; ".join(f"{i['texto']}, {_quando_falado(i, agora)}" for i in itens)


def _acha(itens: list[dict[str, Any]], resto: str) -> list[dict[str, Any]]:
    from ..text import norm
    palavras = [w for w in norm(resto).split() if len(w) > 2 and w not in {"que", "para", "pra", "das", "dos", "meu"}]
    if not palavras:
        return []
    return [i for i in itens if all(w in norm(i["texto"]) for w in palavras)] or \
           [i for i in itens if any(w in norm(i["texto"]).split() for w in palavras)]


class Lembretes(Skill):
    id = "lembretes"
    nome = "Lembretes"
    descricao = ("Lembra você de algo numa hora certa. Ficam guardados no servidor e tocam na caixinha, "
                 "mesmo depois de desligar e ligar.")
    exemplos = ["Kora, me lembra às 18h de comprar pão", "Kora, daqui a 20 minutos me lembra de tirar o bolo",
                "Kora, me lembra amanhã às 9 de ligar pro médico", "Kora, me lembra todo dia às 8 de tomar o remédio", "Kora, quais são meus lembretes?",
                "Kora, cancela o lembrete do médico"]
    ordem = 30

    def reconhece(self, ctx: Ctx) -> bool:
        return bool(_LEMBRA.search(ctx.t))

    async def responder(self, ctx: Ctx) -> Resposta | None:
        t = ctx.t
        ultima = ctx.ultima_resposta()
        agora = now()

        # respostas às perguntas da própria Kora
        m = _PERGUNTA_QUANDO.search(ultima)   # também depois de "Esse horário já passou. "
        if m and not _LEMBRA.search(t):
            h = horario(ctx.text, agora, noite_se_passou=True)
            if h:
                return self._cria(m.group(1), h[0])
        m = _PERGUNTA_HORA.search(ultima)
        if m and not _LEMBRA.search(t):
            h = horario(f"{m.group(1)} {ctx.text}", agora, noite_se_passou=True)
            if h:
                return self._cria(m.group(2), h[0])
        if ultima.startswith(PERGUNTA_O_QUE) and _pendente and not _LEMBRA.search(t):
            if time.time() - _pendente.get("ts", 0) < 300:
                quando = _pendente.pop("quando")
                _pendente.clear()
                texto = _texto_do_lembrete(ctx.text, texto_preparado(ctx.text), [])
                if texto:
                    return self._cria(texto, quando)

        if not _LEMBRA.search(t):
            return None
        itens = todos()
        if _CONSULTA.search(t):
            if not itens:
                return Resposta("Você não tem nenhum lembrete.")
            if len(itens) == 1:
                return Resposta(f"Você tem um lembrete: {_lista_falada(itens)}.")
            if len(itens) > 5:
                return Resposta(f"Você tem {len(itens)} lembretes. Os próximos: {_lista_falada(itens[:5])}.")
            return Resposta(f"Você tem {len(itens)} lembretes: {_lista_falada(itens)}.")
        c = _CANCELA.search(t)
        if c:
            if not itens:
                return Resposta("Você não tem nenhum lembrete.")
            if _TODOS.search(t):
                _gravar([])
                return Resposta("Apaguei todos os lembretes." if len(itens) > 1 else "Apaguei o lembrete.")
            achados = _acha(itens, c.group(3)) or (itens if len(itens) == 1 else [])
            if not achados:
                return Resposta(f"Você tem {len(itens)} lembretes. Qual deles? Por exemplo: cancela o lembrete de {itens[0]['texto']}.")
            ids = {i["id"] for i in achados}
            _gravar([i for i in itens if i["id"] not in ids])
            if len(achados) == 1:
                return Resposta(f"Apaguei o lembrete de {achados[0]['texto']}.")
            return Resposta(f"Apaguei {len(achados)} lembretes.")

        dias = dias_do_pedido(t)
        base = tira_repeticao(ctx.text) if dias else ctx.text     # "todo dia" não é o assunto nem a hora
        s = texto_preparado(base)
        h = horario(base, agora, noite_se_passou=not dias)       # "todo dia às 8" é 8 da manhã
        data_ruim = None if h else data_invalida(base)
        invalido = None if h else data_ruim or horario_invalido(base)
        tirar = h[1] if h else [x for x in (invalido, invalido and onde_esta_a_hora(base)) if x]
        texto = _texto_do_lembrete(ctx.text, s, tirar)
        if invalido:   # "me lembra às 25 horas de dormir", "no dia 30 de fevereiro"
            aviso = "Essa data não existe." if data_ruim else NAO_EXISTE
            return Resposta(f"{aviso} Quando eu te lembro de {texto}?" if texto else f"{aviso} Do que e quando eu te lembro?")
        if dias and h and texto:
            return self._cria(texto, proxima(h[0].hour, h[0].minute, dias, agora), dias)
        if not h:
            dia = None if dias else dia_sem_hora(base)
            if dia:   # "me lembra amanhã de ligar pro médico": falta só a hora
                sem_dia = _texto_do_lembrete(ctx.text, s, [dia[0]])
                if sem_dia:
                    return Resposta(f"A que horas {dia[1]} eu te lembro de {sem_dia}?")
            if texto:
                return Resposta(f"Quando eu te lembro de {texto}?")
            return Resposta("Do que e quando eu te lembro? Por exemplo: me lembra às 18h de comprar pão.")
        if not texto:
            _pendente.clear()
            _pendente.update({"quando": h[0], "ts": time.time()})
            return Resposta(PERGUNTA_O_QUE)
        return self._cria(texto, h[0])

    def _cria(self, texto: str, quando: datetime, dias: tuple[int, ...] | None = None) -> Resposta:
        if not dias and quando <= now():   # "hoje às 8 da manhã" depois das 8: não cria um lembrete que já venceu
            return Resposta(f"{JA_PASSOU} Quando eu te lembro de {texto}?")
        if (quando - now()).days > 366:
            return Resposta("Os lembretes vão até um ano.")
        criar(texto, quando, dias)
        if dias:
            dia, hora = falar_quando(quando, now()).split(" ", 1)
            return Resposta(f"Vou te lembrar de {texto} {falar_dias(dias)} {hora}, a partir de {dia}.")
        return Resposta(f"Vou te lembrar de {texto} {falar_quando(quando, now())}.")

    def status(self):
        n = len(todos())
        return {"pronta": True, "texto": "nenhum lembrete marcado" if not n else f"{n} lembrete{'s' if n > 1 else ''} marcado{'s' if n > 1 else ''}"}


SKILL = Lembretes()
