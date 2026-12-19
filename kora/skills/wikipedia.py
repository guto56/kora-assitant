"""Resumo da Wikipédia em português, como a Alexa faz em "quem é Caetano Veloso?".

"Kora, quem foi Santos Dumont?", "quem é Caetano Veloso?", "o que foi a Revolução Francesa?",
"me fala sobre a Lua", "pesquisa na Wikipédia sobre capivara". Uma chamada à API da Wikipédia
(grátis, sem chave), as duas primeiras frases do verbete, sem os parênteses. Sem IA.

Se não achar um verbete que bata com o pedido (ou a Wikipédia não responder), devolve None e o
pedido segue para a pesquisa ou para a IA. Coisas que mudam ("quem é o presidente") ficam com a
pesquisa na web, que vê o que é de agora.
"""
from __future__ import annotations

import logging
import re
import time
from typing import Any

import httpx

from ..text import norm
from .. import rede
from . import Ctx, Resposta, Skill, restaura

log = logging.getLogger("kora.wikipedia")

API = "https://pt.wikipedia.org/w/api.php"
CACHE_S = 24 * 3600
_http = rede.cliente(timeout=httpx.Timeout(3.0, connect=2.0),
                          headers={"User-Agent": "Kora/1.0 (assistente de voz caseiro; sem fins comerciais)"})
_cache: dict[str, tuple[float, str | None]] = {}

_PEDIDO = re.compile(
    r"^(?:(?:me )?(?:diz|fala|conta) |voce sabe |sabe )?quem (?:foi|era|e|eh) (?P<quem>.+)$|"
    r"^(?:(?:me )?(?:diz|fala|conta) |voce sabe |sabe )?o que (?:foi|era) (?P<oque>.+)$|"
    r"^(?:me )?(?:fala|conta|diz|explica)(?: um pouco| algo| alguma coisa)? (?:sobre|a respeito de|da historia de|"
    r"da historia do|da historia da) (?P<sobre>.+)$|"
    r"^(?:pesquisa|procura|busca|ve|olha|o que diz|o que fala)(?: a| na| no)? wikipedia(?: sobre| de| do| da| o que e)? (?P<wiki1>.+)$|"
    r"^(?:o que (?:e|diz|fala)|quem (?:e|foi)|pesquisa|procura|busca) (?P<wiki2>.+?) na wikipedia$")
# Não é um verbete: a própria Kora, a pessoa, pronomes, perguntas de opinião.
_NAO = re.compile(r"\b(voce|vc|te|tu|seu|sua|seus|suas|eu|meu|minha|meus|minhas|mim|comigo|nos|nosso|nossa|ele|ela|eles|"
                  r"elas|isso|isto|aquilo|esse|essa|este|esta|aqui|ai|la|hoje|agora|ontem|amanha|atual|atualmente|"
                  r"melhor|pior|mais|menos|ganhou|venceu|vai|vou|tem|tinha|fez|faz|disse|falou|ligou|"
                  r"te criou|criador|dono da kora|kora|cora|alexa|siri)\b")
# Cargos e posições que mudam: vão para a pesquisa na web.
_CARGO = re.compile(r"\b(presidente|prefeito|prefeita|governador|governadora|ministro|ministra|senador|deputado|papa|rei|"
                    r"rainha|campeao|campea|lider|tecnico|treinador|ceo|dono|dona|primeiro ministro|vencedor|artilheiro)\b")
_PARENTESES = re.compile(r"\s*\([^()]*\)")
_REFERE = re.compile(r"pode referir|pode se referir|pode significar|desambigua", re.I)


def assunto(texto: str) -> str | None:
    """O que procurar na Wikipédia, com os acentos de quem falou, ou None."""
    t = norm(texto)
    m = _PEDIDO.match(t)
    if not m:
        return None
    x = next(v for v in m.groupdict().values() if v)
    x = re.sub(r"\s+(por favor|pra mim|ai|kora)$", "", x).strip()
    if not x or _NAO.search(x) or _CARGO.search(x) or len(x.split()) > 7:
        return None
    if m.group("quem") is not None and re.match(r"^(o|a|os|as|um|uma) ", x) and len(x.split()) <= 2:
        nome = x.split()[1]
        if not any(w[:1].isupper() and norm(w) == nome for w in re.findall(r"[^\W_]+", texto)):
            return None    # "quem é o cara", "quem é a moça": não é um nome (nome próprio vem com maiúscula)
    return restaura(x, texto)


def limpa(extrato: str, frases: int = 2, limite: int = 240) -> str:   # 19/12: 360 era longo demais para ouvir
    """Tira parênteses (datas, pronúncia), colchetes e espaços; fica com as primeiras frases."""
    s = extrato.replace("\n", " ")
    for _ in range(3):
        s = _PARENTESES.sub("", s)
    s = re.sub(r"\[[^\]]*\]", "", s)
    s = re.sub(r"\s+([,.;:])", r"\1", re.sub(r"\s+", " ", s)).strip()
    partes = re.split(r"(?<=[.!?])\s+(?=[A-ZÁÉÍÓÚÂÊÔÃÕÇ])", s)
    out = ""
    for p in partes[:frases]:
        if out and len(out) + len(p) > limite:
            break
        out = f"{out} {p}".strip()
    if len(out) > limite:
        out = out[:limite].rsplit(" ", 1)[0].rstrip(",;:") + "."
    return out


def _bate(titulo: str, pedido: str) -> bool:
    """O verbete achado tem a ver com o pedido? (pelo menos uma palavra importante em comum)"""
    curtas = {"de", "da", "do", "das", "dos", "a", "o", "as", "os", "e", "em", "um", "uma"}
    pt = {w for w in norm(titulo).split() if w not in curtas}
    pp = {w for w in norm(pedido).split() if w not in curtas}
    return bool(pt & pp) or any(w[:5] == v[:5] for w in pt for v in pp if len(w) >= 5 and len(v) >= 5)


async def resumo(pedido: str) -> str | None:
    chave = norm(pedido)
    guardado = _cache.get(chave)
    if guardado and time.time() - guardado[0] < CACHE_S:
        return guardado[1]
    r = await _http.get(API, params={
        "action": "query", "format": "json", "formatversion": "2", "prop": "extracts|pageprops",
        "exintro": "1", "explaintext": "1", "exsentences": "3", "redirects": "1", "ppprop": "disambiguation",
        "generator": "search", "gsrsearch": pedido, "gsrlimit": "1", "gsrnamespace": "0",
    })
    r.raise_for_status()
    paginas: list[dict[str, Any]] = (r.json().get("query") or {}).get("pages") or []
    texto = None
    if paginas:
        p = paginas[0]
        extrato = p.get("extract") or ""
        desambiguacao = "disambiguation" in (p.get("pageprops") or {}) or _REFERE.search(extrato[:200])
        if extrato and not desambiguacao and _bate(p.get("title") or "", pedido):
            texto = limpa(extrato) or None
    _cache[chave] = (time.time(), texto)
    return texto


class Wikipedia(Skill):
    id = "wikipedia"
    nome = "Wikipédia"
    descricao = ("\"Quem foi\", \"quem é\" e \"o que foi\": lê o começo do verbete da Wikipédia em português "
                 "(grátis, sem conta). Se não achar, a pergunta segue para a pesquisa.")
    exemplos = ["Kora, quem foi Santos Dumont?", "Kora, quem é Caetano Veloso?",
                "Kora, o que foi a Revolução Francesa?", "Kora, me fala sobre capivaras",
                "Kora, pesquisa na Wikipédia sobre o Pantanal"]
    ordem = 85    # depois das skills de ação; antes da pesquisa na web

    def reconhece(self, ctx: Ctx) -> bool:
        return assunto(ctx.text) is not None

    async def responder(self, ctx: Ctx) -> Resposta | None:
        from ..router import needs_web
        x = assunto(ctx.text)
        if not x or needs_web(ctx.text):
            return None
        try:
            texto = await resumo(x)
        except Exception:
            log.warning("wikipedia: falhou", exc_info=True)
            return None      # segue para a pesquisa/IA, sem travar
        if not texto:
            return None
        return Resposta(f"Segundo a Wikipédia: {texto}")

    def status(self):
        return {"pronta": True, "texto": "Wikipédia em português, grátis e sem conta"}


SKILL = Wikipedia()
