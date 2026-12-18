"""Música pelo Spotify da própria Kora (Spotify Web API): tocar, pausar, pular, voltar e
"que música é essa?". Precisa de conta Premium. Quem usa só aperta "Conectar" e autoriza no
Spotify; o app da Kora (SPOTIFY_CLIENT_ID no .env) é configurado uma vez pelo dono (README).
O login é OAuth com PKCE, sem senha nem segredo; o token fica só neste computador. A Kora controla um Spotify aberto (celular, computador, TV, caixinha Connect).
"""
from __future__ import annotations

import logging
import re
from typing import Any
from urllib.parse import urlencode

import httpx

from ..text import norm
from . import INDISPONIVEL, Ajuste, Ctx, Resposta, Skill, restaura
from .. import rede
from .oauth import Tokens, novo_login, volta_do_login

log = logging.getLogger("kora.musica")

AUTORIZAR = "https://accounts.spotify.com/authorize"
TOKEN_URL = "https://accounts.spotify.com/api/token"
API = "https://api.spotify.com/v1"
ESCOPOS = "user-read-playback-state user-modify-playback-state user-read-currently-playing"

NAO_CONECTADO = "O Spotify ainda não está conectado. Dá pra conectar no menu Skills."
SEM_APARELHO = "Não achei nenhum Spotify aberto. Abre o Spotify no celular ou no computador e tenta de novo."
SEM_PREMIUM = "O Spotify só deixa controlar a música com conta Premium."
FALHOU = "O Spotify não respondeu agora."

_http = rede.cliente(timeout=httpx.Timeout(6.0, connect=4.0))  # TLS compartilhado (kora/rede.py)
tokens = Tokens("spotify.json")

_PAUSA = re.compile(r"^(pausa|pause|pausar|da pause|da um pause)( a| o)?( musica| som| spotify| playlist)?$|"
                    r"^(para|pare|parar|desliga|desligar|corta)( a| o) (musica|som|spotify|playlist)$")
_CONTINUA = re.compile(r"^(continua|continuar|continue|despausa|despausar|retoma|retomar|volta a tocar|play|"
                       r"solta o som|pode tocar|toca de novo|tira do pause)( a musica| o spotify| o som)?$|"
                       r"^(toca|tocar|toque|coloca|bota|poe) (musica|uma musica|um som|alguma musica|o spotify|um musica)$")
_PROXIMA = re.compile(r"^(proxima|pula|pular|pule|passa|passar|avanca|skip)( a| essa| esta)?( musica| faixa)?$|"
                      r"^(musica seguinte|proxima faixa|passa essa|pula essa)$")
_ANTERIOR = re.compile(r"^(volta|voltar|anterior)( a| uma)? (musica|faixa)$|^(musica anterior|faixa anterior|a anterior|volta uma)$")
_TOCANDO = re.compile(r"\b((que|qual) (musica|som|cancao) (e essa|e esta|e que ta tocando|ta tocando|esta tocando)|"
                      r"o que (ta|esta) tocando|quem canta (essa|esta|isso)|qual e essa musica|que musica e essa|"
                      r"(nome|qual o nome) dessa musica)\b")
_TOCA_LIVRE = re.compile(r"^(?:toca|tocar|toque|play|reproduz|reproduza|quero ouvir|bota pra tocar|coloca pra tocar|"
                         r"poe pra tocar|solta)(?: ai)? (.+)$")
_TOCA_COM_PALAVRA = re.compile(r"^(?:coloca|coloque|bota|bote|poe|ponha)(?: ai)? (.*\b(?:musica|musicas|cancao|playlist|"
                               r"album|disco|som|spotify)\b.*)$")
_NAO_E_MUSICA = re.compile(r"\b(alarme|timer|despertador|lembrete|telefone|campainha)\b")


def _artistas(item: dict[str, Any]) -> str:
    nomes = [a.get("name", "") for a in item.get("artists") or [] if a.get("name")]
    return " e ".join([", ".join(nomes[:-1]), nomes[-1]]) if len(nomes) > 1 else (nomes[0] if nomes else "")


def entende_busca(t: str) -> tuple[str, str]:
    """'a playlist de rock' -> ('playlist', 'rock'); 'musicas do legiao urbana' -> ('artist', ...)."""
    t = re.sub(r"\b(no|pelo|do) spotify\b", "", t).strip()
    t = re.sub(r"^(pra mim|pra gente|ai)\b", "", t).strip()
    m = re.match(r"^(?:a |uma |o |um )?(playlist|album|disco)(?: (?:de|do|da|dos|das|chamad[oa]))? (.+)$", t)
    if m:
        return ("playlist" if m.group(1) == "playlist" else "album"), m.group(2).strip()
    m = re.match(r"^(?:as |umas |algumas )?(?:musicas|sons|cancoes|hits|sucessos) (?:de|do|da|dos|das) (.+)$|"
                 r"^(?:o |a )?(?:artista|banda|cantor|cantora) (.+)$|^(?:alguma |uma )?(?:coisa|musica) (?:de|do|da|dos|das) (.+)$", t)
    if m:
        return "artist", next(g for g in m.groups() if g).strip()
    t = re.sub(r"^(?:a |uma |o |um )?(?:musica|cancao|faixa|som)(?: chamad[oa])? ", "", t)
    return "track", t.strip()


class Musica(Skill):
    id = "musica"
    nome = "Música (Spotify)"
    descricao = ("Toca, pausa, pula e diz o que está tocando no seu Spotify (precisa de Premium). "
                 "Controla o Spotify aberto no celular, no computador ou na TV.")
    exemplos = ["Kora, toca Legião Urbana", "Kora, toca a playlist de rock", "Kora, pausa a música",
                "Kora, próxima", "Kora, que música é essa?", "Kora, continua"]
    ordem = 50
    conta = "oauth"
    ajustes = [
        Ajuste("client_id", "Client ID do app do Spotify", env="SPOTIFY_CLIENT_ID", oculto=True),
        Ajuste("dispositivo", "Tocar de preferência em", ajuda="Nome do aparelho no Spotify (ex.: PC do Augusto). "
               "Vazio: o que estiver tocando, ou o primeiro que aparecer."),
    ]

    # ---------- entender
    def _pedido(self, ctx: Ctx) -> tuple[str, Any] | None:
        t = ctx.t
        if _NAO_E_MUSICA.search(t):
            return None
        if _PAUSA.match(t):
            return "pausa", None
        if _CONTINUA.match(t):
            return "continua", None
        if _PROXIMA.match(t):
            return "proxima", None
        if _ANTERIOR.match(t):
            return "anterior", None
        if _TOCANDO.search(t):
            return "tocando", None
        m = _TOCA_LIVRE.match(t) or _TOCA_COM_PALAVRA.match(t)
        if m:
            tipo, busca = entende_busca(m.group(1))
            busca = re.sub(r"\b(pra tocar|pra mim)\b", "", busca).strip()
            if busca:
                return "toca", (tipo, restaura(busca, ctx.text))
            return "continua", None
        return None

    def reconhece(self, ctx: Ctx) -> bool:
        return self._pedido(ctx) is not None

    async def responder(self, ctx: Ctx) -> Resposta | None:
        pedido = self._pedido(ctx)
        if not pedido:
            return None
        if not tokens.conectado() or not self.ajuste("client_id"):
            return Resposta(NAO_CONECTADO)
        acao, arg = pedido
        try:
            if acao == "pausa":
                r = await self._player("PUT", "/me/player/pause")
                return Resposta(self._erro(r) or "Pausei.")
            if acao == "continua":
                r = await self._player("PUT", "/me/player/play")
                return Resposta(self._erro(r) or "Voltando.")
            if acao == "proxima":
                r = await self._player("POST", "/me/player/next")
                return Resposta(self._erro(r) or "Próxima.")
            if acao == "anterior":
                r = await self._player("POST", "/me/player/previous")
                return Resposta(self._erro(r) or "Voltei uma.")
            if acao == "tocando":
                return Resposta(await self._o_que_toca())
            return Resposta(await self._tocar(*arg))
        except Exception:
            log.warning("spotify falhou", exc_info=True)
            return Resposta(FALHOU)

    # ---------- Spotify
    async def _token(self) -> str:
        valido = tokens.valido()
        if valido:
            return valido
        d = tokens.ler()
        if not d.get("refresh_token"):
            raise RuntimeError("Spotify não conectado")
        r = await _http.post(TOKEN_URL, data={"grant_type": "refresh_token", "refresh_token": d["refresh_token"],
                                              "client_id": self.ajuste("client_id")})
        if r.status_code >= 400:
            raise RuntimeError(f"renovar token: HTTP {r.status_code}")
        tokens.guardar_resposta(r.json())
        return tokens.valido()

    async def _api(self, metodo: str, caminho: str, **kw) -> httpx.Response:
        for tentativa in range(2):
            r = await _http.request(metodo, API + caminho, headers={"Authorization": f"Bearer {await self._token()}"}, **kw)
            if r.status_code == 401 and tentativa == 0:
                d = tokens.ler()
                d["expira"] = 0
                from .. import dados
                dados.gravar(tokens.arquivo, d)   # força renovar e tenta de novo
                continue
            return r
        return r

    async def _aparelho(self) -> str | None:
        r = await self._api("GET", "/me/player/devices")
        if r.status_code >= 400:
            return None
        aparelhos = [a for a in r.json().get("devices") or [] if not a.get("is_restricted")]
        preferido = norm(self.ajuste("dispositivo"))
        if preferido:
            for a in aparelhos:
                if preferido in norm(a.get("name", "")):
                    return a.get("id")
        ativo = next((a for a in aparelhos if a.get("is_active")), None)
        return (ativo or (aparelhos[0] if aparelhos else {})).get("id")

    async def _player(self, metodo: str, caminho: str, corpo: dict | None = None) -> httpx.Response:
        params: dict[str, str] = {}
        preferido = self.ajuste("dispositivo")
        if preferido and caminho == "/me/player/play" and corpo:
            aid = await self._aparelho()
            if aid:
                params["device_id"] = aid
        r = await self._api(metodo, caminho, params=params, json=corpo)
        if r.status_code == 404:   # nenhum aparelho ativo: escolhe um e tenta de novo
            aid = await self._aparelho()
            if aid:
                r = await self._api(metodo, caminho, params={"device_id": aid}, json=corpo)
        return r

    @staticmethod
    def _erro(r: httpx.Response) -> str:
        if r.status_code < 300:
            return ""
        if r.status_code == 404:
            return SEM_APARELHO
        if r.status_code == 403:
            try:
                motivo = r.json().get("error", {}).get("reason", "")
            except ValueError:
                motivo = ""
            return SEM_PREMIUM if motivo == "PREMIUM_REQUIRED" or not motivo else "O Spotify não deixou fazer isso agora."
        return FALHOU

    async def _o_que_toca(self) -> str:
        r = await self._api("GET", "/me/player/currently-playing", params={"additional_types": "episode"})
        if r.status_code == 204 or not r.content:
            return "Não tem nada tocando no Spotify."
        if r.status_code >= 400:
            return self._erro(r)
        j = r.json()
        item = j.get("item") or {}
        if not item:
            return "Não tem nada tocando no Spotify."
        if item.get("type") == "episode":
            return f"Tá tocando {item.get('name')}, do {item.get('show', {}).get('name', 'podcast')}."
        quem = _artistas(item)
        pausada = "" if j.get("is_playing") else " Está pausada."
        return f"Tá tocando {item.get('name')}" + (f", de {quem}." if quem else ".") + pausada

    async def _tocar(self, tipo: str, busca: str) -> str:
        tipos = {"track": "track", "artist": "artist", "playlist": "playlist", "album": "album"}[tipo]
        r = await self._api("GET", "/search", params={"q": busca, "type": tipos if tipo != "track" else "track,artist",
                                                      "limit": 1, "market": "from_token"})
        if r.status_code >= 400:
            return self._erro(r)
        j = r.json()
        if tipo == "track":
            faixa = ((j.get("tracks") or {}).get("items") or [None])[0]
            artista = ((j.get("artists") or {}).get("items") or [None])[0]
            # "toca Legião Urbana": o nome bate com um artista, toca o artista
            if artista and norm(artista.get("name", "")) == norm(busca):
                tipo, achado = "artist", artista
            elif faixa:
                achado = faixa
            elif artista:
                tipo, achado = "artist", artista
            else:
                return f"Não achei {busca} no Spotify."
        else:
            achado = ((j.get(tipos + "s") or {}).get("items") or [None])[0]
            if not achado:
                return f"Não achei {busca} no Spotify."
        corpo = {"uris": [achado["uri"]]} if tipo == "track" else {"context_uri": achado["uri"]}
        r = await self._player("PUT", "/me/player/play", corpo)
        erro = self._erro(r)
        if erro:
            return erro
        nome = achado.get("name", busca)
        if tipo == "track":
            quem = _artistas(achado)
            return f"Tocando {nome}" + (f", de {quem}." if quem else ".")
        if tipo == "playlist":
            return f"Tocando a playlist {nome}."
        if tipo == "album":
            return f"Tocando o álbum {nome}" + (f", de {_artistas(achado)}." if _artistas(achado) else ".")
        return f"Tocando {nome}."

    async def pausar_se_tocando(self) -> None:
        """"Kora, para" com nada tocando na caixinha: pausa o Spotify se estiver tocando."""
        if not tokens.conectado() or not self.ajuste("client_id"):
            return
        try:
            r = await self._api("GET", "/me/player")
            if r.status_code == 200 and r.content and r.json().get("is_playing"):
                await self._api("PUT", "/me/player/pause")
        except Exception:
            log.warning("spotify: pausar falhou", exc_info=True)

    # ---------- menu
    def conectada(self) -> bool | None:
        return tokens.conectado()

    def disponivel(self) -> bool:
        return bool(self.ajuste("client_id"))

    def conta_nome(self) -> str:
        return str(tokens.ler().get("conta") or "")

    def status(self):
        if not self.disponivel():
            return {"pronta": False, "texto": INDISPONIVEL}
        if not tokens.conectado():
            return {"pronta": False, "texto": "Conecte sua conta do Spotify (precisa de Premium)."}
        return {"pronta": True, "texto": "Conectada."}

    async def conectar(self, base_url: str, extra: dict[str, Any] | None = None) -> str:
        client_id = self.ajuste("client_id")
        if not client_id:
            raise RuntimeError(INDISPONIVEL)
        redirect = f"{base_url}/oauth/{self.id}/callback"
        state, desafio = novo_login(self.id, redirect)
        return AUTORIZAR + "?" + urlencode({
            "client_id": client_id, "response_type": "code", "redirect_uri": redirect, "scope": ESCOPOS,
            "code_challenge_method": "S256", "code_challenge": desafio, "state": state})

    async def callback(self, code: str, state: str, base_url: str) -> None:
        p = volta_do_login(self.id, state)
        r = await _http.post(TOKEN_URL, data={
            "grant_type": "authorization_code", "code": code, "redirect_uri": p["redirect"],
            "client_id": self.ajuste("client_id"), "code_verifier": p["verificador"]})
        if r.status_code >= 400:
            log.warning("spotify recusou o login: HTTP %s %s", r.status_code, r.text[:200])
            raise RuntimeError("o Spotify não aceitou o login. Tente de novo.")
        tokens.guardar_resposta(r.json())
        try:   # nome da conta para o cartão ("Conectado como ...")
            me = await self._api("GET", "/me")
            if me.status_code == 200:
                j = me.json()
                tokens.guardar(conta=j.get("display_name") or j.get("email") or j.get("id") or "")
        except Exception:
            log.warning("spotify: não leu o nome da conta", exc_info=True)

    async def desconectar(self) -> None:
        tokens.apagar()


SKILL = Musica()
