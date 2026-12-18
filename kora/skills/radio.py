"""Rádio online e sons para dormir, como a Alexa ("toca a rádio Jovem Pan", "som de chuva").

Rádio: a nuvem procura a estação no radio-browser.info (catálogo aberto e grátis de rádios na
internet, sem conta nem chave) e manda os endereços para a caixinha, que toca o stream no próprio
navegador (static/device/midia.js). Sons para dormir (chuva, mar, ventilador, ruído branco...) são
gerados na caixinha, sem internet. Os dois aceitam "por 30 minutos" e "desliga em 1 hora".

  {"t":"acao","tipo":"midia","ordem":"radio","nome":"Jovem Pan","urls":["https://…"],"segundos":0}
  {"t":"acao","tipo":"midia","ordem":"som","som":"chuva","nome":"som de chuva","segundos":3600}
  {"t":"acao","tipo":"midia","ordem":"desligar_em","segundos":1800}
  {"t":"acao","tipo":"midia","ordem":"parar"}

A caixinha conta o que está tocando em estado.midia ({"tipo","nome","ate"}).
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Any

import httpx

from ..text import norm
from .. import rede
from . import Ajuste, Ctx, Resposta, Skill, restaura
from .numeros import duracao, falar_duracao, sem_duracao

log = logging.getLogger("kora.radio")

# servidores do radio-browser.info (se um não responder, tenta o próximo)
SERVIDORES = ["https://de1.api.radio-browser.info", "https://de2.api.radio-browser.info",
              "https://fi1.api.radio-browser.info"]
CACHE_S = 3600
SOM_PADRAO_S = 3600          # som para dormir sem tempo dito: 1 hora, como a Alexa
FALHOU = "Não consegui procurar rádios agora."
_CODECS = {"MP3", "AAC", "AAC+", "OGG", "OPUS", "FLAC"}   # o que o Chrome toca sem nada extra

_http = rede.cliente(timeout=httpx.Timeout(4.0, connect=3.0), follow_redirects=True,
                          headers={"User-Agent": "Kora/1.0 (assistente de voz caseiro)"})
_cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}

# ---------------------------------------------------------------- sons para dormir
SONS: dict[str, tuple[str, str]] = {   # palavra -> (som da caixinha, nome falado)
    "chuva": ("chuva", "som de chuva"), "tempestade": ("chuva", "som de chuva"),
    "mar": ("mar", "som do mar"), "ondas": ("mar", "som do mar"), "onda": ("mar", "som do mar"),
    "praia": ("mar", "som do mar"), "oceano": ("mar", "som do mar"),
    "ventilador": ("ventilador", "som de ventilador"), "vento": ("ventilador", "som de vento"),
    "ruido branco": ("branco", "ruído branco"), "barulho branco": ("branco", "ruído branco"),
    "chiado": ("branco", "ruído branco"), "ruido rosa": ("rosa", "ruído rosa"),
    "ruido marrom": ("marrom", "ruído marrom"),
}
_SOM_PALAVRA = "|".join(sorted(SONS, key=len, reverse=True))
_SOM = re.compile(
    rf"^(?:(?:toca|tocar|toque|coloca|coloque|bota|poe|liga|ligar|quero|quero ouvir|me da|faz|faca)(?: ai)?(?: um| uma| o| a)? )?"
    rf"(?:(?:som|sons|barulho|barulhinho|barulhos|audio)(?: de| do| da| das| dos)? )?({_SOM_PALAVRA})"
    rf"(?: pra dormir| para dormir| pra relaxar| para relaxar)?(?: .*)?$")
_RELAXA = re.compile(
    r"^(?:(?:toca|tocar|toque|coloca|bota|poe|liga|quero ouvir)(?: ai)?(?: um| uma| uns| umas| o| os)? )?"
    r"(?:som|sons|barulhos?) (?:pra|para|de) (?:dormir|relaxar|ninar|sono)(?: .*)?$|"
    r"^(?:(?:toca|tocar|coloca|bota|liga)(?: ai)?(?: um| uns| os)? )?(?:som|sons|barulhos?) (?:relaxantes?|ambientes?|da natureza)(?: .*)?$")
# "toca chuva" sem "som" pode ser música ("Chuva", do Xamã...): só com som/barulho ou ruído
_SOM_SEM_PALAVRA_OK = {"ruido branco", "barulho branco", "ruido rosa", "ruido marrom"}
_NOITE_TODA = re.compile(r"\b(a noite toda|a noite inteira|sem parar|sem desligar|ate eu mandar parar|pra sempre|direto)\b")

# ---------------------------------------------------------------- rádio
_RADIO = re.compile(
    r"^(?:(?:toca|tocar|toque|coloca|coloque|bota|bote|poe|ponha|liga|ligar|ligue|sintoniza|sintonize|abre|"
    r"quero ouvir|quero escutar)(?: ai)?(?: na| a| o| uma| um| no)? )?(?:radio|radios|estacao de radio)\b ?(.*)$")
_TOCA_FM = re.compile(
    r"^(?:toca|tocar|toque|coloca|bota|poe|liga|ligar|sintoniza|quero ouvir)(?: ai)?(?: a| na)? (.+ fm(?: \d{2,3}(?: \d)?)?)$")
_GENERO = re.compile(r"^(?:de|do|da) (.+)$")
_GENEROS = {"rock": "rock", "pop": "pop", "jazz": "jazz", "sertanejo": "sertanejo", "samba": "samba",
            "pagode": "pagode", "mpb": "mpb", "gospel": "gospel", "evangelica": "gospel", "classica": "classical",
            "musica classica": "classical", "noticia": "news", "noticias": "news", "esporte": "sports",
            "esportes": "sports", "futebol": "sports", "funk": "funk", "forro": "forro", "reggae": "reggae",
            "eletronica": "electronic", "anos 80": "80s", "anos 90": "90s", "lofi": "lofi", "lo fi": "lofi",
            "infantil": "kids", "catolica": "catholic", "romantica": "romantic", "blues": "blues", "country": "country",
            "hip hop": "hip-hop", "rap": "rap", "axe": "axe", "brega": "brega"}

# ---------------------------------------------------------------- desligar / parar / o que toca
_DESLIGA_EM = re.compile(
    r"^(?:(?:desliga|desligue|desligar|para|pare|parar|encerra)(?: de tocar)?(?: a| o| os| as)?"
    r"(?: radio| som| musica| barulho| chuva| ruido| isso)?(?: de [a-z ]+)? (?:em|daqui a|daqui|depois de|dentro de)|"
    r"(?:timer|temporizador) (?:de sono|pra dormir|para dormir|pra desligar(?: a radio| o som)?|para desligar(?: a radio| o som)?)(?: de| em)?|"
    r"(?:para|pare) de tocar (?:em|daqui a|daqui)) (.+)$")
_PARA = re.compile(
    r"^(?:desliga|desligue|desligar|para|pare|parar|fecha|tira|chega de|cala)(?: a| o| os| as| esse| essa| esses)?"
    r" (?:radio|som|sons|barulho|ruido|chuva|mar|ventilador|som de [a-z ]+|ruido [a-z]+|barulho de [a-z ]+)$")
_O_QUE_TOCA = re.compile(r"^(?:que|qual) (?:radio|estacao|som)(?: e essa| e esse| e esta| ta tocando| esta tocando| e)$|"
                         r"^(?:o que|que que) (?:ta|esta) tocando$|^qual o nome dessa radio$")


def _segundos(t: str) -> int:
    d = duracao(t)
    return d[0] if d else 0


def _limpa_nome(texto_prep: str) -> str:
    s = re.sub(r"\b(?:por|durante|ate|pra|para|de|ai|agora|ao vivo|online|por favor|pra mim|a noite toda|"
               r"a noite inteira|sem parar)\s*$", "", texto_prep).strip()
    s = re.sub(r"\b(?:por|durante) *$", "", s).strip()
    s = re.sub(r"^(?:a|o|na|no|da|do)\s+", "", s).strip()
    return s


def _nome_bonito(nome: str) -> str:
    nome = re.sub(r"\s+", " ", re.sub(r"[|_\-–—]+", " ", nome)).strip()
    return nome[:60]


def _cabe(est: dict[str, Any]) -> bool:
    url = str(est.get("url_resolved") or est.get("url") or "")
    if not url.startswith(("http://", "https://")) or url.lower().endswith((".m3u8", ".pls", ".m3u")):
        return False
    if str(est.get("hls", 0)) in ("1", "True", "true"):
        return False
    codec = str(est.get("codec") or "").upper()
    return not codec or codec in _CODECS or codec == "UNKNOWN"


async def _busca(params: dict[str, str]) -> list[dict[str, Any]]:
    chave = repr(sorted(params.items()))
    hit = _cache.get(chave)
    if hit and time.time() - hit[0] < CACHE_S:
        return hit[1]
    base = {"hidebroken": "true", "order": "clickcount", "reverse": "true", "limit": "25"}
    ultimo: Exception | None = None
    for srv in SERVIDORES:
        try:
            r = await _http.get(f"{srv}/json/stations/search", params={**base, **params})
            r.raise_for_status()
            dados = r.json()
            if not isinstance(dados, list):
                raise ValueError("resposta estranha")
            ests = [e for e in dados if isinstance(e, dict) and _cabe(e)]
            _cache[chave] = (time.time(), ests)
            return ests
        except Exception as e:       # servidor fora do ar: tenta o próximo
            ultimo = e
            log.info("radio-browser %s falhou: %s", srv, e)
    raise ultimo or RuntimeError("sem servidor")


def _escolhe(ests: list[dict[str, Any]], nome: str = "") -> list[dict[str, Any]]:
    """Ordena: nome que bate com tudo o que a pessoa falou primeiro, depois as mais ouvidas."""
    alvo = [w for w in norm(nome).split() if w not in ("radio", "fm")]
    def nota(e: dict[str, Any]) -> tuple[int, int, int]:
        n = norm(str(e.get("name") or ""))
        tem = sum(1 for w in alvo if re.search(rf"\b{re.escape(w)}\b", n))
        https = 1 if str(e.get("url_resolved") or "").startswith("https") else 0
        try:
            cliques = int(e.get("clickcount") or 0)
        except (TypeError, ValueError):
            cliques = 0
        return (tem, https, cliques)
    ordenadas = sorted(ests, key=nota, reverse=True)
    if alvo:
        ordenadas = [e for e in ordenadas if nota(e)[0] >= max(1, (len(alvo) + 1) // 2)]
    return ordenadas


def _contar_clique(est: dict[str, Any]) -> None:
    """O radio-browser pede para avisar cada rádio tocada (ajuda a ordenar as mais ouvidas)."""
    uuid = str(est.get("stationuuid") or "")
    if not re.fullmatch(r"[0-9a-fA-F-]{8,64}", uuid):
        return
    async def vai() -> None:
        try:
            await _http.get(f"{SERVIDORES[0]}/json/url/{uuid}")
        except Exception:
            pass
    try:
        asyncio.get_running_loop().create_task(vai())
    except RuntimeError:
        pass


class Radio(Skill):
    id = "radio"
    nome = "Rádio e sons para dormir"
    descricao = ("Rádios online do Brasil e do mundo (catálogo aberto radio-browser.info, grátis e sem conta) e "
                 "sons para dormir feitos na própria caixinha: chuva, mar, ventilador e ruído branco. "
                 "Dá pra pedir para desligar sozinho.")
    exemplos = ["Kora, toca a rádio Jovem Pan", "Kora, toca uma rádio de rock", "Kora, som de chuva por 30 minutos",
                "Kora, ruído branco a noite toda", "Kora, desliga a rádio em 20 minutos"]
    ordem = 18    # antes dos timers ("timer de sono"), do clima ("chuva") e do Spotify ("toca…")
    ajustes = [Ajuste("favorita", "Rádio favorita",
                      ajuda="Nome da rádio que toca quando você diz só “Kora, liga o rádio”. Ex.: Antena 1")]

    # ---------- entender
    def _pedido(self, ctx: Ctx) -> tuple[str, Any] | None:
        t = re.sub(r"^(?:kora|ei kora|por favor)\s+", "", ctx.t)
        t = re.sub(r"\s+(?:por favor|pra mim)$", "", t)
        midia = ctx.estado.get("midia") if isinstance(ctx.estado, dict) else None
        if _DESLIGA_EM.match(t) and _segundos(t):
            return "desligar_em", _segundos(t)
        if midia and _PARA.match(t):
            return "parar", None
        if midia and _O_QUE_TOCA.match(t):
            return "o_que", midia
        m = _SOM.match(t)
        if m:
            palavra = m.group(1)
            tem_som = re.search(r"\b(som|sons|barulho|barulhinho|barulhos|audio)\b", t) or palavra in _SOM_SEM_PALAVRA_OK
            if tem_som and not re.search(r"\b(vai|previsao|tempo|hoje|amanha)\b.*\b(chover|chuva)\b|\bchove\b", t):
                return "som", (palavra, t)
        if _RELAXA.match(t):
            return "som", ("chuva", t)
        m = _RADIO.match(t)
        if m:
            return "radio", (m.group(1).strip(), t)
        m = _TOCA_FM.match(t)
        if m:
            return "radio", (m.group(1).strip(), t)
        return None

    def reconhece(self, ctx: Ctx) -> bool:
        return self._pedido(ctx) is not None

    # ---------- responder
    async def responder(self, ctx: Ctx) -> Resposta | None:
        pedido = self._pedido(ctx)
        if not pedido:
            return None
        tipo, dado = pedido
        midia = ctx.estado.get("midia") if isinstance(ctx.estado, dict) else None
        if tipo == "desligar_em":
            if not midia:
                return Resposta("Não tem rádio nem som tocando na caixinha agora.")
            return Resposta(f"Combinado, desligo daqui a {falar_duracao(dado)}.",
                            [{"tipo": "midia", "ordem": "desligar_em", "segundos": int(dado)}])
        if tipo == "parar":
            return Resposta("", [{"tipo": "midia", "ordem": "parar"}])
        if tipo == "o_que":
            nome = str(dado.get("nome") or "")
            if dado.get("tipo") == "radio":
                return Resposta(f"Está tocando a rádio {nome}." if nome else "Está tocando uma rádio.")
            return Resposta(f"Está tocando {nome}." if nome else "Está tocando um som para dormir.")
        if tipo == "som":
            palavra, t = dado
            som, nome = SONS[palavra]
            if _NOITE_TODA.search(t):
                seg, quando = 0, " a noite toda"
            else:
                seg = _segundos(t) or SOM_PADRAO_S
                quando = f" por {falar_duracao(seg)}"
            return Resposta(f"Tocando {nome}{quando}.",
                            [{"tipo": "midia", "ordem": "som", "som": som, "nome": nome, "segundos": seg}])
        return await self._radio(ctx, *dado)

    async def _radio(self, ctx: Ctx, resto: str, t: str) -> Resposta:
        seg = 0 if _NOITE_TODA.search(t) else _segundos(t)
        resto_sem = _limpa_nome(sem_duracao(resto)) if seg else _limpa_nome(resto)
        resto_sem = re.sub(r"\b(?:a noite toda|a noite inteira|sem parar)\b", "", resto_sem).strip()
        genero = ""
        m = _GENERO.match(resto_sem)
        if m and m.group(1) in _GENEROS:
            genero = _GENEROS[m.group(1)]
        elif resto_sem in _GENEROS:
            genero = _GENEROS[resto_sem]
        nome = "" if genero else resto_sem
        if nome in ("", "qualquer", "alguma", "uma", "qualquer uma", "brasileira", "do brasil", "boa"):
            nome = ""
        if not nome and not genero:
            nome = self.ajuste("favorita").strip()
        falado = restaura(nome, ctx.text) if nome and nome != self.ajuste("favorita").strip() else nome
        try:
            if genero:
                ests = await _busca({"tag": genero, "countrycode": "BR"})
                if len(ests) < 3:
                    ests = ests + await _busca({"tag": genero})
                ests = _escolhe(ests)
            elif nome:
                ests = _escolhe(await _busca({"name": falado, "countrycode": "BR"}), falado)
                if not ests:
                    ests = _escolhe(await _busca({"name": falado}), falado)
                if not ests and " fm" in f" {norm(falado)}":
                    sem_fm = re.sub(r"\s*\bfm\b.*$", "", falado, flags=re.I).strip()
                    if sem_fm:
                        ests = _escolhe(await _busca({"name": sem_fm, "countrycode": "BR"}), sem_fm)
            else:
                ests = _escolhe(await _busca({"countrycode": "BR"}))
        except Exception:
            return Resposta(FALHOU)
        if not ests:
            if genero:
                return Resposta("Não achei uma rádio desse estilo.")
            return Resposta(f"Não achei a rádio {falado}.")
        primeira = ests[0]
        # endereços de reserva: a mesma rádio (url e url_resolved) e, se pediu estilo, outras parecidas
        if genero or not nome:
            reservas = ests[:3]
        else:   # rádio pelo nome: só outras transmissões da mesma rádio
            reservas = [primeira] + [x for x in ests[1:4] if norm(str(x.get("name"))) == norm(str(primeira.get("name")))]
        urls: list[str] = []
        for e in reservas:
            for u in (e.get("url_resolved"), e.get("url")):
                if isinstance(u, str) and u.startswith(("http://", "https://")) and u not in urls:
                    urls.append(u)
        titulo = _nome_bonito(str(primeira.get("name") or falado or "rádio"))
        _contar_clique(primeira)
        quando = f" por {falar_duracao(seg)}" if seg else ""
        fala = f"Tocando a rádio {titulo}{quando}." if not re.match(r"(?i)r[aá]dio\b", titulo) else f"Tocando a {titulo}{quando}."
        return Resposta(fala, [{"tipo": "midia", "ordem": "radio", "nome": titulo, "urls": urls[:5], "segundos": seg}])


SKILL = Radio()
