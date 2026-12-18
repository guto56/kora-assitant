"""Notícias do dia, como o "resumo de notícias" da Alexa: lê as manchetes de um feed RSS aberto.

Padrão: Agência Brasil (agência pública da EBC; o conteúdo pode ser reproduzido citando a fonte, e a
Kora fala "Notícias da Agência Brasil"). Dá pra trocar por qualquer RSS no menu Skills.
"Kora, quais as notícias?", "últimas notícias", "manchetes de hoje". Só as manchetes, sem IA.
Se o feed não responder, o pedido vai para a pesquisa na web (quando ligada), senão diz que não conseguiu.
Notícia sobre um assunto ("notícias do Flamengo") fica com a pesquisa na web.
"""
from __future__ import annotations

import html
import logging
import re
import time
import xml.etree.ElementTree as ET

import httpx

from ..text import norm
from .. import rede
from . import Ajuste, Ctx, Resposta, Skill, get

log = logging.getLogger("kora.noticias")

AGENCIA_BRASIL = "https://agenciabrasil.ebc.com.br/rss/ultimasnoticias/feed.xml"
CACHE_S = 600
MAX_BYTES = 2_000_000
FALHOU = "Não consegui pegar as notícias agora."

_http = rede.cliente(timeout=httpx.Timeout(4.0, connect=3.0), follow_redirects=True,
                          headers={"User-Agent": "Kora/1.0 (assistente de voz caseiro)"})
_cache: dict[str, tuple[float, list[str]]] = {}

_PEDIDO = re.compile(
    r"^(?:(?:kora|ei|por favor) )*(?:quais (?:sao |as |sao as )?|qual (?:e |a )?|me (?:da|de|fala|diz|conta|passa|le) |"
    r"fala |le |leia |toca |da |tem |o que tem de |alguma |traz )?(?:as |a |os )?(?:ultimas |principais |novas |"
    r"mais recentes )?(?:noticias|noticia|manchetes|novidades do dia)(?: mais recentes| principais)?"
    r"(?: (?:de hoje|do dia|de agora|agora|do brasil|da manha|da tarde|da noite|do momento|novas|por favor))*$|"
    r"^(?:o que|que) (?:ta|esta) acontecendo(?: no brasil| no mundo| hoje)?$|^resumo (?:das|de) noticias(?: de hoje)?$|"
    r"^(?:quais|o que) (?:sao )?(?:as )?novidades(?: de hoje| do dia)?$")
_QUANTAS = [("3", "3 manchetes"), ("5", "5 manchetes")]


def _texto(el: ET.Element | None) -> str:
    if el is None:
        return ""
    s = "".join(el.itertext())
    s = html.unescape(re.sub(r"<[^>]+>", " ", s))
    return re.sub(r"\s+", " ", s).strip()


def manchetes(xml: bytes, limite: int = 5) -> list[str]:
    """Títulos de um RSS 2.0 ou Atom, na ordem do feed, sem repetidos."""
    raiz = ET.fromstring(xml)
    itens = raiz.findall(".//item") or raiz.findall(".//{http://www.w3.org/2005/Atom}entry")
    out: list[str] = []
    for it in itens:
        titulo = _texto(it.find("title")) or _texto(it.find("{http://www.w3.org/2005/Atom}title"))
        titulo = titulo.rstrip(" .")
        if titulo and norm(titulo) not in {norm(x) for x in out}:
            out.append(titulo)
        if len(out) >= limite:
            break
    return out


async def buscar(url: str, limite: int) -> list[str]:
    guardado = _cache.get(url)
    if guardado and time.time() - guardado[0] < CACHE_S:
        return guardado[1][:limite]
    r = await _http.get(url)
    r.raise_for_status()
    if len(r.content) > MAX_BYTES:
        raise ValueError("feed grande demais")
    lista = manchetes(r.content, 10)
    if not lista:
        raise ValueError("feed sem manchetes")
    _cache[url] = (time.time(), lista)
    return lista[:limite]


def frase(fonte: str, lista: list[str]) -> str:
    ordinais = ["Primeira", "Segunda", "Terceira", "Quarta", "Quinta"]
    partes = [f"{ordinais[i]}: {t}." for i, t in enumerate(lista[:5])]
    return f"Notícias {fonte}. " + " ".join(partes)


class Noticias(Skill):
    id = "noticias"
    nome = "Notícias"
    descricao = ("Lê as manchetes do dia de um site de notícias aberto (padrão: Agência Brasil, grátis e sem conta). "
                 "Notícia de um assunto específico vai para a pesquisa na web.")
    exemplos = ["Kora, quais as notícias?", "Kora, últimas notícias", "Kora, manchetes de hoje",
                "Kora, o que tá acontecendo no Brasil?"]
    ordem = 86    # antes da pesquisa na web, que pegaria "notícia"
    ajustes = [
        Ajuste("rss", "Endereço do RSS (opcional)", padrao="",
               ajuda="Vazio usa a Agência Brasil. Cole o endereço de outro feed RSS se preferir."),
        Ajuste("quantas", "Quantas manchetes", tipo="opcoes", padrao="3", opcoes=_QUANTAS),
    ]

    def reconhece(self, ctx: Ctx) -> bool:
        return bool(_PEDIDO.match(norm(ctx.text)))

    def _fonte(self) -> tuple[str, str]:
        url = self.ajuste("rss").strip()
        if url.startswith(("http://", "https://")) and " " not in url:
            return url, "do seu feed"
        return AGENCIA_BRASIL, "da Agência Brasil"

    async def responder(self, ctx: Ctx) -> Resposta | None:
        if not self.reconhece(ctx):
            return None
        url, fonte = self._fonte()
        try:
            lista = await buscar(url, int(self.ajuste("quantas") or 3))
        except Exception:
            log.warning("noticias: feed falhou", exc_info=True)
            pesquisa = get("pesquisa")
            if pesquisa and pesquisa.ativa() and pesquisa.status().get("pronta"):
                return Resposta(rota="web")
            return Resposta(FALHOU)
        return Resposta(frase(fonte, lista))

    def status(self):
        url, fonte = self._fonte()
        return {"pronta": True, "texto": "fonte: Agência Brasil" if url == AGENCIA_BRASIL else "fonte: seu feed RSS"}

    async def ao_mudar(self) -> None:
        _cache.clear()


SKILL = Noticias()
