"""Listas: "coloca arroz e feijão na lista de compras", "o que tem na lista?", "tira o arroz da lista".

Guardadas no servidor (.kora/listas.json). Sem nome, a lista é a de compras.
"""
from __future__ import annotations

import re
from typing import Any

from .. import dados
from ..text import norm
from . import Ctx, Resposta, Skill, restaura

ARQUIVO = "listas.json"
PADRAO = "compras"

_NOME = r"(?: (?:de|do|da|dos|das|pro|pra|para o|para a))? ?([a-z0-9][a-z0-9 ]*)?"
_LISTA = rf"(?:minha |a minha |a )?lista{_NOME}"
_POE = re.compile(r"^(?:(?:kora|por favor|ei) )*(?:coloca|coloque|colocar|poe|ponha|por|bota|bote|adiciona|adicione|"
                  r"adicionar|inclui|inclua|acrescenta|acrescente|anota|anote|salva|salve|joga|joga ai)"
                  rf" (.+?) (?:na|a|em|para a|pra|no|nas) {_LISTA}$")
_TIRA = re.compile(r"^(?:(?:kora|por favor|ei) )*(?:tira|tire|tirar|remove|remova|remover|apaga|apague|risca|risque|"
                   rf"exclui|exclua|deleta|delete) (.+?) (?:da|de|do) {_LISTA}$")
_LIMPA = re.compile(r"^(?:(?:kora|por favor|ei) )*(?:limpa|limpe|limpar|apaga|apague|esvazia|esvazie|zera|zere|"
                    rf"apaga tudo da|tira tudo da)(?: toda)? {_LISTA}$")
_LE = re.compile(r"^(?:(?:kora|por favor|ei) )*(?:(?:o que|que que|oque|q) (?:tem|ha|esta|ta|eu tenho|tenho|falta) "
                 rf"(?:na|em) {_LISTA}|(?:le|leia|fala|diz|mostra|me fala|me diz|me le|ler) {_LISTA}|"
                 rf"(?:qual|como) (?:e|esta|ta) {_LISTA}|{_LISTA})$")
# 19/12: "cria uma lista de presentes" ia para a IA ("não entendi"). A lista nasce com o primeiro item.
_CRIA = re.compile(r"^(?:(?:kora|por favor|ei) )*(?:cria|crie|criar|faz|faca|fazer|monta|monte|abre|abra|comeca|comece|"
                   r"inicia|inicie|quero|nova)(?: uma| a)?(?: nova)? lista(?: (?:de|do|da|dos|das|pro|pra|para o|para a) "
                   r"([a-z0-9][a-z0-9 ]*))?$")
_QUAIS = re.compile(r"\b(quais|que) listas\b")
_TEM_LISTA = re.compile(r"\blistas?\b")
_SEP = re.compile(r"\s+(?:e|mais|tambem)\s+|\s*,\s*")


def _todas() -> dict[str, list[str]]:
    d = dados.ler(ARQUIVO, {})
    return {str(k): [str(x) for x in v] for k, v in d.items() if isinstance(v, list)}


def _gravar(listas: dict[str, list[str]]) -> None:
    dados.gravar(ARQUIVO, {k: v for k, v in listas.items() if v})


def _grupo(m: re.Match) -> str:
    return next((g for g in m.groups() if g), "")


def _nome(bruto: str | None) -> str:
    n = (bruto or "").strip()
    n = re.sub(r"^(de|do|da|dos|das|pro|pra) ", "", n)
    n = re.sub(r"\b(por favor|ai|agora)$", "", n).strip()
    return n or PADRAO


def _itens(trecho: str, original: str) -> list[str]:
    out = []
    for p in _SEP.split(trecho):
        p = re.sub(r"^(o|a|os|as|um|uma|uns|umas|tambem|mais) ", "", p.strip()).strip()
        if p:
            out.append(restaura(p, original))
    return out


def _juntar(itens: list[str]) -> str:
    return itens[0] if len(itens) == 1 else ", ".join(itens[:-1]) + " e " + itens[-1]


def _maiuscula(s: str) -> str:
    return s[:1].upper() + s[1:]


class Listas(Skill):
    id = "listas"
    nome = "Listas"
    descricao = "Lista de compras e outras listas com nome. Ficam guardadas no servidor."
    exemplos = ["Kora, coloca arroz e feijão na lista de compras", "Kora, o que tem na lista?",
                "Kora, tira o arroz da lista", "Kora, coloca ligar pro banco na lista de tarefas",
                "Kora, limpa a lista de compras"]
    ordem = 35

    def reconhece(self, ctx: Ctx) -> bool:
        t = ctx.t
        return bool(_TEM_LISTA.search(t) and (_CRIA.search(t) or _POE.search(t) or _TIRA.search(t) or _LIMPA.search(t)
                                              or _LE.search(t) or _QUAIS.search(t)))

    async def responder(self, ctx: Ctx) -> Resposta | None:
        t = re.sub(r"^(kora|cora) (e )?", "", norm(ctx.text.replace(",", " e ")))   # "leite, pão e café": a vírgula separa itens
        if not _TEM_LISTA.search(t):
            return None
        listas = _todas()
        if _QUAIS.search(t):
            nomes = [n for n, v in listas.items() if v]
            if not nomes:
                return Resposta("Você não tem nenhuma lista.")
            return Resposta("Você tem a lista de " + _juntar(nomes) + ".")
        m = _CRIA.search(t)
        if m:
            nome = _nome(m.group(1))
            if listas.get(nome):
                return Resposta(f"Você já tem a lista de {nome}, com {len(listas[nome])} "
                                f"{'item' if len(listas[nome]) == 1 else 'itens'}.")
            return Resposta(f"Pronto. É só dizer o que colocar na lista de {nome}.")
        m = _LIMPA.search(t)
        if m:
            nome = _nome(_grupo(m))
            if not listas.get(nome):
                return Resposta(f"A lista de {nome} já está vazia.")
            listas.pop(nome, None)
            _gravar(listas)
            return Resposta(f"Limpei a lista de {nome}.")
        m = _POE.search(t)
        if m:
            nome = _nome(m.group(2))
            itens = _itens(m.group(1), ctx.text)
            atual = listas.setdefault(nome, [])
            ja = {norm(x) for x in atual}
            novos = [i for i in itens if norm(i) not in ja]
            if not novos:
                return Resposta(_maiuscula(_juntar(itens)) + f" já {'está' if len(itens) == 1 else 'estão'} na lista de {nome}.")
            atual.extend(novos)
            _gravar(listas)
            return Resposta(f"Coloquei {_juntar(novos)} na lista de {nome}.")
        m = _TIRA.search(t)
        if m:
            nome = _nome(m.group(2))
            atual = listas.get(nome, [])
            tirados, faltou = [], []
            for i in _itens(m.group(1), ctx.text):
                achado = next((x for x in atual if norm(x) == norm(i)), None) or \
                         next((x for x in atual if norm(i) in norm(x)), None)
                if achado:
                    atual.remove(achado)
                    tirados.append(achado)
                else:
                    faltou.append(i)
            if tirados:
                _gravar(listas)
            fala = f"Tirei {_juntar(tirados)} da lista de {nome}." if tirados else ""
            if faltou:
                fala = (fala + " " if fala else "") + f"Não achei {_juntar(faltou)} na lista de {nome}."
            return Resposta(fala)
        m = _LE.search(t)
        if m:
            nome = _nome(_grupo(m))
            itens = listas.get(nome, [])
            if not itens:
                return Resposta(f"A lista de {nome} está vazia.")
            return Resposta(f"Na lista de {nome} tem {_juntar(itens)}.")
        return None

    def status(self):
        listas = {n: v for n, v in _todas().items() if v}
        if not listas:
            return {"pronta": True, "texto": "nenhuma lista ainda"}
        return {"pronta": True, "texto": ", ".join(f"{n}: {len(v)} {'item' if len(v) == 1 else 'itens'}" for n, v in listas.items())}


SKILL = Listas()
