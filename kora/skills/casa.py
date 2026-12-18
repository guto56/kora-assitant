"""Casa: luzes, tomadas e o resto do Home Assistant por voz.

Comando claro ("acende a luz da sala", "desliga a tomada do quarto") roda direto, sem IA.
O resto vai para a IA com as ferramentas do Home Assistant. Sem conexão, a Kora só avisa que a
casa não está conectada.

Conectar é como nos apps: a pessoa digita o endereço da casa, aperta "Conectar", entra na tela
de login do próprio Home Assistant e autoriza. É o login oficial do Home Assistant (OAuth com
client_id = endereço da Kora); o token fica só neste computador e é renovado sozinho.
HA_URL/HA_TOKEN no .env continuam valendo para quem preferir (dono da Kora).
"""
from __future__ import annotations

import logging
import re
import time
from typing import Any
from urllib.parse import urlencode, urlsplit

import httpx

from ..integrations.homeassistant import DOMAIN_HINTS, OFF_RE, ON_RE, QUERY_RE, ha
from . import Ajuste, Ctx, Resposta, Skill
from .. import rede
from .oauth import Tokens, novo_login, volta_do_login

log = logging.getLogger("kora.casa")

NAO_CONECTADA = "A casa ainda não está conectada. Dá pra conectar no menu Skills."
SEM_ENDERECO = "Digite o endereço da sua casa (ex.: http://homeassistant.local:8123)."

_http = rede.cliente(timeout=httpx.Timeout(8.0, connect=4.0))  # TLS compartilhado (kora/rede.py)
tokens = Tokens("homeassistant.json")


def endereco(texto: str) -> str:
    """'homeassistant.local:8123' -> 'http://homeassistant.local:8123'. Vazio se não parece endereço."""
    t = (texto or "").strip().rstrip("/")
    if t and not re.match(r"^https?://", t, re.I):
        if "://" in t:
            return ""
        t = "http://" + t
    p = urlsplit(t)
    if p.scheme not in ("http", "https") or not p.hostname or " " in t:
        return ""
    return f"{p.scheme}://{p.netloc}{p.path.rstrip('/')}"
_APARELHO = re.compile(r"\b(" + "|".join(sorted(set(DOMAIN_HINTS) - {"temperatura", "umidade", "som", "ar"})) +
                       r"|ar condicionado|ar-condicionado|interruptor|lampada|abajur)\b")


def _e_da_casa(t: str) -> bool:
    if not _APARELHO.search(t):
        return False
    return bool(ON_RE.match(t) or OFF_RE.match(t) or QUERY_RE.search(t))


class Casa(Skill):
    id = "casa"
    nome = "Casa (Home Assistant)"
    descricao = "Liga e desliga luzes, tomadas e outros aparelhos da casa pelo Home Assistant."
    exemplos = ["Kora, acende a luz da sala", "Kora, desliga a tomada do quarto", "Kora, a luz da cozinha está acesa?",
                "Kora, apaga todas as luzes"]
    ordem = 80
    conta = "oauth"
    conta_campo = {"id": "url", "rotulo": "Endereço da casa", "placeholder": "http://homeassistant.local:8123"}
    ajustes = [   # jeito antigo/avançado: endereço e token no .env (ou salvos antes desta versão)
        Ajuste("url", "Endereço do Home Assistant", env="HA_URL", oculto=True),
        Ajuste("token", "Token de acesso", tipo="senha", env="HA_TOKEN", oculto=True),
    ]

    def reconhece(self, ctx: Ctx) -> bool:
        return _e_da_casa(ctx.t)

    async def responder(self, ctx: Ctx) -> Resposta | None:
        if not ha.enabled:
            return Resposta(NAO_CONECTADA) if _e_da_casa(ctx.t) else None
        direto = await ha.try_direct(ctx.text)
        return Resposta(direto) if direto else None   # o resto vai para a IA com as ferramentas da casa

    # ---------- conexão
    def conexao_propria(self) -> bool:
        """Conectou um Home Assistant próprio (login ou HA_URL/HA_TOKEN)? Sem isso, o `ha` pode estar
        ligado no motor escondido da Kora (cartões de marca), que não conta como "Casa conectada"."""
        if tokens.ler().get("refresh_token") and tokens.ler().get("url"):
            return True
        return bool(self.ajuste("url") and self.ajuste("token"))

    def conectada(self) -> bool | None:
        return ha.enabled and self.conexao_propria()

    def conta_nome(self) -> str:
        d = tokens.ler()
        if d.get("refresh_token") and d.get("conta"):
            return str(d["conta"])
        return urlsplit(ha.url).hostname or ""

    def status(self) -> dict:
        if not ha.enabled:
            return {"pronta": False, "texto": "Conecte seu Home Assistant."}
        if not self.conexao_propria():
            n = len(ha.entities)
            return {"pronta": True, "texto": f"Usando as marcas ativadas na Kora ({n} aparelhos). "
                                             "Para usar um Home Assistant seu, conecte aqui."}
        n = len(ha.entities)
        return {"pronta": True, "texto": f"Conectada, {n} aparelhos." if n else "Conectada."}

    async def ao_mudar(self) -> None:
        d = tokens.ler()
        if d.get("refresh_token") and d.get("url"):
            await ha.configurar(d["url"], "", provedor=self._token)
        elif self.ajuste("url") and self.ajuste("token"):
            await ha.configurar(self.ajuste("url"), self.ajuste("token"))
        else:
            await ha.configurar("", "")
            from ..aparelhos import motor   # sem casa própria: usa o motor da Kora, se estiver ligado
            await motor.aplicar_ha()

    async def _token(self) -> str:
        """Token válido do login do Home Assistant; renova quando vence (dura uns 30 min)."""
        valido = tokens.valido()
        if valido:
            return valido
        d = tokens.ler()
        r = await _http.post(d["url"] + "/auth/token", data={
            "grant_type": "refresh_token", "refresh_token": d.get("refresh_token", ""), "client_id": d.get("client_id", "")})
        if r.status_code >= 400:
            raise RuntimeError(f"o Home Assistant recusou renovar o acesso (HTTP {r.status_code})")
        tokens.guardar_resposta(r.json())
        return tokens.valido()

    async def conectar(self, base_url: str, extra: dict[str, Any] | None = None) -> str:
        url = endereco(str((extra or {}).get("url") or "")) or tokens.ler().get("url") or endereco(self.ajuste("url"))
        if not url:
            raise RuntimeError(SEM_ENDERECO)
        client_id = base_url + "/"
        redirect = f"{base_url}/oauth/{self.id}/callback"
        state, desafio = novo_login(self.id, redirect, ha_url=url, client_id=client_id)
        return url + "/auth/authorize?" + urlencode({
            "client_id": client_id, "redirect_uri": redirect, "state": state, "response_type": "code",
            "code_challenge_method": "S256", "code_challenge": desafio})

    async def callback(self, code: str, state: str, base_url: str) -> None:
        p = volta_do_login(self.id, state)
        url = p["ha_url"]
        try:
            r = await _http.post(url + "/auth/token", data={
                "grant_type": "authorization_code", "code": code, "client_id": p["client_id"],
                "code_verifier": p["verificador"]})
        except httpx.HTTPError as exc:
            raise RuntimeError("a Kora não conseguiu falar com o Home Assistant. Confira o endereço.") from exc
        if r.status_code >= 400:
            log.warning("HA recusou o login: HTTP %s %s", r.status_code, r.text[:200])
            raise RuntimeError("o Home Assistant não aceitou o login. Tente de novo.")
        tokens.apagar()
        tokens.guardar(url=url, client_id=p["client_id"])
        tokens.guardar_resposta(r.json())
        conta = urlsplit(url).hostname or url
        try:   # nome da casa no Home Assistant ("Casa do Augusto")
            cfg = await _http.get(url + "/api/config", headers={"Authorization": f"Bearer {tokens.valido()}"})
            if cfg.status_code == 200:
                conta = cfg.json().get("location_name") or conta
        except Exception:
            log.warning("HA: não leu o nome da casa", exc_info=True)
        tokens.guardar(conta=conta, conectada_em=int(time.time()))
        await self.ao_mudar()

    async def desconectar(self) -> None:
        d = tokens.ler()
        tokens.apagar()
        if d.get("refresh_token") and d.get("url"):   # apaga o acesso da Kora no Home Assistant também
            try:
                await _http.post(d["url"] + "/auth/revoke", data={"token": d["refresh_token"]})
            except Exception:
                log.warning("HA: revogar falhou", exc_info=True)
        from . import guardar_ajustes
        guardar_ajustes(self, {"_limpar": ["url", "token"]})   # o jeito antigo, salvo pelo menu
        await self.ao_mudar()   # se HA_URL/HA_TOKEN estiverem no .env, eles continuam valendo


SKILL = Casa()
