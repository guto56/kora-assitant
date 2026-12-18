"""Timers e alarmes. Quem conta o tempo e toca é a caixinha (sobrevive a recarregar a página);
a nuvem só entende o pedido e manda a ordem:

  {"t":"acao","tipo":"timer","id":"…","nome":"arroz","alarme":false,"fim":<ms desde 1970>,"dur":600}
  {"t":"acao","tipo":"cancelar_timer","ids":["…"]}

A caixinha manda junto com cada pedido os timers que estão correndo (estado.timers), para
responder "quanto falta?" e "cancela o timer do arroz".
"""
from __future__ import annotations

import re
import time
import uuid
from datetime import datetime
from typing import Any

from ..text import norm, now
from . import Ctx, Resposta, Skill
from .numeros import duracao, falar_duracao, falar_quando, horario, horario_invalido, sem_duracao, texto_preparado
from .repeticao import dias_do_pedido, falar_dias, nome_curto, proxima, tira_repeticao

TIMER_W = r"(timer|timers|temporizador|temporizadores|cronometro|contagem regressiva)"
ALARME_W = r"(alarme|alarmes|despertador|despertadores)"
_TEM_TIMER = re.compile(rf"\b{TIMER_W}\b")
_TEM_ALARME = re.compile(rf"\b{ALARME_W}\b|\bme acord\w*\b|\bdesperta\w*\b")
_AVISA = re.compile(r"\b(me avisa|me chama|avisa|me chame|me avise)\b.*\b(daqui a|daqui|em|dentro de)\b")
_CONSULTA = re.compile(
    r"\b(quanto (tempo )?(falta|faltam|resta|restam|ta faltando)|quanto (que )?falta|"
    rf"quais (sao )?(os )?(meus )?{TIMER_W}|quais (sao )?(os )?(meus )?{ALARME_W}|"
    rf"(tem|tenho|ha) (algum |alguns )?{TIMER_W}|(tem|tenho|ha) (algum |alguns )?{ALARME_W}|"
    rf"(lista|listar|fala|diz) (os |meus )?({TIMER_W}|{ALARME_W})|"
    rf"(que horas|pra que horas|para que horas) (e|ta|esta) (o |meu )?{ALARME_W})")
_CANCELA = re.compile(r"\b(cancela|cancelar|cancele|apaga|apagar|apague|remove|remover|tira|tirar|exclui|excluir|"
                      r"desliga|desligar|desativa|desativar|zera|zerar|esquece)\b"
                      rf"|^(?:kora )?(para|pare|parar)( o| a| os| as| todos os| todas as)? ({TIMER_W}|{ALARME_W})")
_TODOS = re.compile(r"\b(todos|todas|tudo)\b")
_CONECTOR_NOME = r"(?:d[oa]s?|pr[oa]s?|para(?: o| a| os| as)?|chamad[oa]|com (?:o )?nome(?: de)?)"
_NOME_DEPOIS = re.compile(rf"\b{TIMER_W}\s+{_CONECTOR_NOME}\s+([a-z0-9 ]+)")
_NOME_FIM = re.compile(rf"\b{_CONECTOR_NOME}\s+([a-z ]+)$")
_RUIDO_NOME = {"de", "do", "da", "por", "favor", "agora", "ai", "pra", "para", "um", "uma", "o", "a", "e",
               "minuto", "minutos", "hora", "horas", "segundo", "segundos", "timer", "kora"}

PERGUNTA_DURACAO = "De quanto tempo é o timer?"
PERGUNTA_ALARME = "Para que horas é o alarme?"
PERGUNTA_QUAL = "Qual timer: "


def _limpa_nome(s: str) -> str:
    words = [w for w in s.split() if not w.isdigit()]
    while words and words[-1] in _RUIDO_NOME:
        words.pop()
    while words and words[0] in _RUIDO_NOME:
        words.pop(0)
    nome = " ".join(words[:4])
    return nome


def nome_do_timer(t: str) -> str:
    s = sem_duracao(t)
    m = _NOME_DEPOIS.search(s)
    if m:
        nome = _limpa_nome(m.group(2))
        if nome:
            return nome
    m = _NOME_FIM.search(s)
    if m:
        return _limpa_nome(m.group(1))
    return ""


def _agora_ms() -> int:
    return int(time.time() * 1000)


def _lista(ctx: Ctx) -> list[dict[str, Any]]:
    agora = _agora_ms()
    out = []
    for item in ctx.estado.get("timers") or []:
        try:
            fim = int(item.get("fim"))
        except (TypeError, ValueError):
            continue
        if fim > agora - 1000:
            repetir = item.get("repetir") or []
            out.append({"id": str(item.get("id") or ""), "nome": str(item.get("nome") or ""),
                        "alarme": bool(item.get("alarme")), "fim": fim,
                        "repetir": tuple(sorted({int(d) for d in repetir if str(d).isdigit() and int(d) < 7}))
                        if isinstance(repetir, list) else ()})
    out.sort(key=lambda x: x["fim"])
    return out


def _rotulo(item: dict[str, Any]) -> str:
    if item["alarme"]:
        return f"alarme {item['nome']}" if item["nome"] else "alarme"
    return f"timer {('do ' + item['nome']) if item['nome'] else ''}".strip()


def _falta(item: dict[str, Any]) -> str:
    seg = max(0, (item["fim"] - _agora_ms()) / 1000)
    if item["alarme"]:
        quando = datetime.fromtimestamp(item["fim"] / 1000, tz=now().tzinfo)
        return falar_quando(quando, now())
    if seg > 300:
        seg = round(seg / 60) * 60
    return falar_duracao(int(seg))


def _consulta(itens: list[dict[str, Any]], so_alarme: bool | None) -> str:
    if so_alarme is not None:
        itens = [i for i in itens if i["alarme"] == so_alarme]
    if not itens:
        return "Não tem nenhum alarme." if so_alarme else "Não tem nenhum timer."
    if len(itens) == 1:
        i = itens[0]
        if i["alarme"]:
            return f"O {_rotulo(i)} está marcado para {_falta(i)}."
        f = _falta(i)
        return f"{'Falta' if f.startswith(('1 ', 'um ', 'uma ')) else 'Faltam'} {f}{(' no timer do ' + i['nome']) if i['nome'] else ''}."
    partes = []
    for i in itens[:5]:
        nome = i["nome"] or ("alarme" if i["alarme"] else "sem nome")
        f = _falta(i)
        verbo = "para" if i["alarme"] else ("falta" if f.startswith(("1 ", "um ", "uma ")) else "faltam")
        partes.append(f"{nome}, {verbo} {f}")
    return f"São {len(itens)}: " + "; ".join(partes) + "."


def _acha_por_nome(itens: list[dict[str, Any]], t: str) -> list[dict[str, Any]]:
    palavras = set(t.split())
    achados = [i for i in itens if i["nome"] and set(norm(i["nome"]).split()) <= palavras]
    return achados


class Timers(Skill):
    id = "timers"
    nome = "Timers e alarmes"
    descricao = ("Vários timers ao mesmo tempo, com nome, e alarmes por horário, também repetindo (todo dia, "
                 "de segunda a sexta). A caixinha conta o tempo e toca, mesmo sem internet, e eles continuam depois de recarregar a página.")
    exemplos = ["Kora, timer de 10 minutos", "Kora, timer do arroz de 15 minutos", "Kora, quanto falta no timer?",
                "Kora, cancela o timer do arroz", "Kora, alarme para as 6 e meia", "Kora, me acorda amanhã às 7",
                "Kora, alarme de segunda a sexta às 6 e meia"]
    ordem = 20

    def reconhece(self, ctx: Ctx) -> bool:
        t = ctx.t
        return bool(_TEM_TIMER.search(t) or _TEM_ALARME.search(t) or (_AVISA.search(t) and duracao(t)))

    async def responder(self, ctx: Ctx) -> Resposta | None:
        t = ctx.t
        itens = _lista(ctx)
        ultima = ctx.ultima_resposta()
        tem_timer = bool(_TEM_TIMER.search(t))
        tem_alarme = bool(_TEM_ALARME.search(t))

        # respostas às perguntas da própria Kora (modo conversa: "10 minutos", "às 7", "o do arroz")
        if ultima == PERGUNTA_DURACAO and not tem_alarme:
            d = duracao(t)
            if d:
                return self._novo_timer(d[0], nome_do_timer(t))
        if ultima.endswith(PERGUNTA_ALARME) and not tem_timer:
            h = horario(t, now())
            if h:
                return self._novo_alarme(h[0])
        if ultima.startswith(PERGUNTA_QUAL):
            achados = _acha_por_nome(itens, t)
            if len(achados) == 1:
                return self._cancela(achados)

        if not (tem_timer or tem_alarme or (_AVISA.search(t) and duracao(t))):
            if _CONSULTA.search(t) and re.search(r"\bquanto (tempo )?(que )?(falta|resta)", t) and itens:
                return Resposta(_consulta(_acha_por_nome(itens, t) or itens, None))   # "quanto falta pro arroz?"
            return None

        so_alarme = True if tem_alarme and not tem_timer else False if tem_timer and not tem_alarme else None

        if _CONSULTA.search(t):
            achados = _acha_por_nome(itens, t)
            return Resposta(_consulta(achados or itens, so_alarme))

        if _CANCELA.search(t):
            if ctx.estado.get("tocando") and re.search(r"\b(desliga|para|parar|desligar)\b", t):
                return Resposta("", [{"tipo": "parar"}])
            alvo = [i for i in itens if so_alarme is None or i["alarme"] == so_alarme]
            if not alvo:
                return Resposta("Não tem nenhum alarme." if so_alarme else "Não tem nenhum timer.")
            if _TODOS.search(t):
                return self._cancela(alvo)
            dias = dias_do_pedido(t)
            achados = _acha_por_nome(alvo, t) or [i for i in alvo if dias and i.get("repetir") == dias]
            if achados:
                return self._cancela(achados)
            if len(alvo) == 1:
                return self._cancela(alvo)
            nomes = [i["nome"] for i in alvo if i["nome"]]
            if len(nomes) == len(alvo):
                return Resposta(PERGUNTA_QUAL + " ou ".join([", ".join(nomes[:-1]), nomes[-1]]) + "?")
            return Resposta(f"Tem {len(alvo)} {'alarmes' if so_alarme else 'timers'}. Quer cancelar todos?")

        if tem_alarme and not tem_timer:
            dias = dias_do_pedido(t)
            if dias:      # "alarme de segunda a sexta às 7", "me acorda todo dia às 6"
                h = horario(tira_repeticao(t), now())
                if not h:
                    return Resposta(PERGUNTA_ALARME)
                return self._novo_alarme_repetido(h[0].hour, h[0].minute, dias)
            h = horario(t, now())
            if not h:
                return Resposta(("Esse horário não existe. " if horario_invalido(t) else "") + PERGUNTA_ALARME)
            return self._novo_alarme(h[0])

        d = duracao(t)
        if not d:
            return Resposta(PERGUNTA_DURACAO)
        return self._novo_timer(d[0], nome_do_timer(t))

    # ---------- ordens para a caixinha
    def _novo_timer(self, seg: int, nome: str) -> Resposta:
        if seg > 24 * 3600:
            return Resposta("O timer vai até 24 horas.")
        acao = {"tipo": "timer", "id": uuid.uuid4().hex[:10], "nome": nome, "alarme": False,
                "fim": _agora_ms() + seg * 1000, "dur": seg}
        fala = f"Timer do {nome}, {falar_duracao(seg)}." if nome else f"Timer de {falar_duracao(seg)}."
        return Resposta(fala, [acao])

    def _novo_alarme(self, quando: datetime) -> Resposta:
        if quando <= now():   # "alarme hoje às 8 da manhã" depois das 8
            return Resposta(f"Esse horário já passou. {PERGUNTA_ALARME}")
        acao = {"tipo": "timer", "id": uuid.uuid4().hex[:10], "nome": "", "alarme": True,
                "fim": int(quando.timestamp() * 1000), "dur": 0}
        return Resposta(f"Alarme para {falar_quando(quando, now())}.", [acao])

    def _novo_alarme_repetido(self, hora: int, minuto: int, dias: tuple[int, ...]) -> Resposta:
        agora = now()
        primeiro = proxima(hora, minuto, dias, agora)
        acao = {"tipo": "timer", "id": uuid.uuid4().hex[:10], "nome": nome_curto(dias), "alarme": True,
                "fim": int(primeiro.timestamp() * 1000), "dur": 0, "repetir": list(dias)}
        dia, hora_falada = falar_quando(primeiro, agora).split(" ", 1)
        return Resposta(f"Alarme {falar_dias(dias)} {hora_falada}, a partir de {dia}.", [acao])

    def _cancela(self, itens: list[dict[str, Any]]) -> Resposta:
        acao = {"tipo": "cancelar_timer", "ids": [i["id"] for i in itens]}
        if len(itens) == 1:
            r = _rotulo(itens[0])
            return Resposta(f"{r[0].upper() + r[1:]} cancelado.", [acao])
        return Resposta(f"Cancelei {len(itens)}.", [acao])


SKILL = Timers()

__all__ = ["SKILL", "nome_do_timer", "texto_preparado"]
