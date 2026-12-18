"""Tuya / Smart Life pela conta: o botão "Conectar conta" abre o login oficial da Tuya (OAuth 2.0
do Tuya Developer Platform), a pessoa entra com a conta do app Smart Life ou Tuya Smart e a Kora
passa a ver e controlar os aparelhos pela nuvem da Tuya. Por ser nuvem, funciona com aparelhos
de outra casa também (o ar do quarto do pai, a casa de praia).

O dono da Kora cria UM projeto no Tuya Developer Platform e põe no .env:
  TUYA_CLIENT_ID, TUYA_CLIENT_SECRET e TUYA_REGIAO (us, eu, cn, in, us-e, eu-w; Brasil = us).
Sem isso o cartão aparece como "Indisponível". Passo a passo no README.

Assinatura dos pedidos: HMAC-SHA256 (documentação "Sign requests for cloud authorization").
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import time
from typing import Any
from urllib.parse import urlencode, urlsplit

import httpx

from .. import dados
from . import Dispositivo

log = logging.getLogger("kora.tuya")

REGIOES = {
    "us": "https://openapi.tuyaus.com", "us-e": "https://openapi-ueaz.tuyaus.com",
    "eu": "https://openapi.tuyaeu.com", "eu-w": "https://openapi-weaz.tuyaeu.com",
    "cn": "https://openapi.tuyacn.com", "in": "https://openapi.tuyain.com",
}
DOMINIOS_OK = ("tuyaus.com", "tuyaeu.com", "tuyacn.com", "tuyain.com")
ARQUIVO = "tuya.json"
CACHE_S = 30

# categoria da Tuya -> tipo da Kora (as mais comuns)
CATEGORIAS = {
    "dj": "luz", "dd": "luz", "xdd": "luz", "fwd": "luz", "dc": "luz", "tgq": "luz", "tgkg": "luz",
    "cz": "tomada", "pc": "tomada", "kg": "tomada", "tdq": "tomada", "qn": "outro",
    "kt": "ar", "ktkzq": "ar", "infrared_ac": "ar",
    "fs": "ventilador", "fsd": "ventilador", "cl": "cortina", "clkg": "cortina", "ms": "fechadura",
    "ds": "tv", "wsdcg": "sensor", "pir": "sensor", "mcs": "sensor", "ywbj": "sensor", "sd": "outro",
}
CHAVES_LIGA = ("switch_led", "switch", "switch_1", "switch_on", "power", "Power")


def credenciais() -> tuple[str, str]:
    return os.getenv("TUYA_CLIENT_ID", "").strip(), os.getenv("TUYA_CLIENT_SECRET", "").strip()


def base_regiao() -> str:
    return REGIOES.get(os.getenv("TUYA_REGIAO", "us").strip().lower(), REGIOES["us"])


def base_valida(url: str) -> str:
    """O platform_url que a Tuya manda na volta do login (data center da conta), só se for da Tuya."""
    p = urlsplit(url or "")
    host = (p.hostname or "").lower()
    if p.scheme == "https" and any(host == d or host.endswith("." + d) for d in DOMINIOS_OK):
        return f"https://{host}"
    return ""


def assinar(client_id: str, secret: str, metodo: str, caminho: str, corpo: bytes, token: str, t: str, nonce: str) -> str:
    """sign = HMAC-SHA256(secret, client_id + token + t + nonce + stringToSign), em maiúsculas.
    stringToSign = MÉTODO \\n sha256(corpo) \\n (cabeçalhos assinados, nenhum) \\n caminho?query (query ordenada)."""
    p = urlsplit(caminho)
    query = "&".join(sorted(p.query.split("&"))) if p.query else ""
    url = p.path + (f"?{query}" if query else "")
    s = "\n".join([metodo.upper(), hashlib.sha256(corpo or b"").hexdigest(), "", url])
    msg = client_id + token + t + nonce + s
    return hmac.new(secret.encode(), msg.encode(), hashlib.sha256).hexdigest().upper()


class ErroTuya(RuntimeError):
    pass


class Tuya:
    def __init__(self) -> None:
        self.transporte: httpx.AsyncBaseTransport | None = None   # testes trocam por um falso
        self._http: httpx.AsyncClient | None = None
        self._cache: list[dict[str, Any]] = []
        self._lido = float("-inf")   # nunca leu (time.monotonic() é pequeno logo depois de ligar o computador)

    def _cliente(self) -> httpx.AsyncClient:
        if self._http is None:
            self._http = httpx.AsyncClient(timeout=httpx.Timeout(10.0, connect=5.0), transport=self.transporte)
        return self._http

    # ---------- situação
    def disponivel(self) -> bool:
        cid, sec = credenciais()
        return bool(cid and sec)

    def conectada(self) -> bool:
        d = dados.ler(ARQUIVO, {})
        return bool(isinstance(d, dict) and d.get("refresh_token") and d.get("uid"))

    def conta(self) -> str:
        d = dados.ler(ARQUIVO, {})
        return str(d.get("conta") or "Conta Smart Life") if isinstance(d, dict) else ""

    # ---------- pedidos assinados
    async def pedir(self, metodo: str, caminho: str, corpo: Any = None, com_token: bool = True,
                    base: str = "") -> Any:
        cid, sec = credenciais()
        if not (cid and sec):
            raise ErroTuya("a conta Tuya ainda não está disponível nesta Kora")
        token = await self.token() if com_token else ""
        bruto = json.dumps(corpo, separators=(",", ":")).encode() if corpo is not None else b""
        t, nonce = str(int(time.time() * 1000)), secrets.token_hex(16)
        cab = {"client_id": cid, "t": t, "nonce": nonce, "sign_method": "HMAC-SHA256",
               "sign": assinar(cid, sec, metodo, caminho, bruto, token, t, nonce)}
        if token:
            cab["access_token"] = token
        if bruto:
            cab["Content-Type"] = "application/json"
        base = base or str(dados.ler(ARQUIVO, {}).get("base") or "") or base_regiao()
        try:
            r = await self._cliente().request(metodo, base + caminho, content=bruto or None, headers=cab)
        except httpx.HTTPError as exc:
            raise ErroTuya("a Kora não conseguiu falar com a Tuya agora") from exc
        try:
            j = r.json()
        except ValueError:
            raise ErroTuya(f"a Tuya respondeu HTTP {r.status_code}") from None
        if not j.get("success"):
            codigo = j.get("code")
            if codigo in (1010, 1011, 1012) and com_token:   # token vencido/inválido
                self._esquecer_token()
            raise ErroTuya(f"a Tuya recusou ({codigo}: {j.get('msg', '')})")
        return j.get("result")

    def _esquecer_token(self) -> None:
        d = dados.ler(ARQUIVO, {})
        d["expira"] = 0
        dados.gravar(ARQUIVO, d)

    async def token(self) -> str:
        d = dados.ler(ARQUIVO, {})
        if d.get("access_token") and d.get("expira", 0) > time.time():
            return d["access_token"]
        if not d.get("refresh_token"):
            raise ErroTuya("a conta Tuya não está conectada")
        r = await self.pedir("GET", f"/v1.0/token/{d['refresh_token']}", com_token=False)
        self._guardar(r)
        return r["access_token"]

    def _guardar(self, r: dict[str, Any], **extra: Any) -> None:
        d = dados.ler(ARQUIVO, {})
        d.update(access_token=r["access_token"], refresh_token=r.get("refresh_token") or d.get("refresh_token", ""),
                 expira=time.time() + int(r.get("expire_time") or 3600) - 120, uid=r.get("uid") or d.get("uid", ""),
                 **extra)
        dados.gravar(ARQUIVO, d)

    # ---------- login oficial (OAuth 2.0)
    def url_login(self, redirect: str, state: str) -> str:
        cid, _ = credenciais()
        base = os.getenv("TUYA_LOGIN_URL", "").strip() or (base_regiao() + "/login/open/tuya/login/v1/index.html")
        q = {"client_id": cid, "redirect_uri": redirect, "state": state}
        schema = os.getenv("TUYA_APP_SCHEMA", "tuyasmart").strip()
        if schema:
            q["app_schema"] = schema
        return base + "?" + urlencode(q)

    async def trocar_codigo(self, code: str, platform_url: str = "") -> None:
        base = base_valida(platform_url) or base_regiao()
        r = await self.pedir("GET", f"/v1.0/token?code={code}&grant_type=2", com_token=False, base=base)
        dados.gravar(ARQUIVO, {})
        self._guardar(r, base=base, conectada_em=int(time.time()))
        try:
            info = await self.pedir("GET", f"/v1.0/users/{r['uid']}/infos")
            nome = (info or {}).get("nick_name") or (info or {}).get("username") or ""
            if nome:
                d = dados.ler(ARQUIVO, {})
                d["conta"] = str(nome)[:60]
                dados.gravar(ARQUIVO, d)
        except ErroTuya:
            pass
        self._lido = float("-inf")

    def desconectar(self) -> None:
        try:
            dados.caminho(ARQUIVO).unlink()
        except FileNotFoundError:
            pass
        self._cache, self._lido = [], float("-inf")

    # ---------- aparelhos
    async def atualizar(self, forcar: bool = False) -> list[dict[str, Any]]:
        if not self.conectada():
            self._cache = []
            return []
        if not forcar and time.monotonic() - self._lido < CACHE_S:
            return self._cache
        uid = dados.ler(ARQUIVO, {}).get("uid", "")
        r = await self.pedir("GET", f"/v1.0/users/{uid}/devices")
        self._cache = [d for d in (r or []) if isinstance(d, dict) and d.get("id")]
        self._lido = time.monotonic()
        return self._cache

    def dispositivos(self) -> list[Dispositivo]:
        out = []
        for d in self._cache:
            st = {s.get("code"): s.get("value") for s in d.get("status") or [] if isinstance(s, dict)}
            chave = next((c for c in CHAVES_LIGA if c in st), None)
            tipo = CATEGORIAS.get(str(d.get("category") or ""), "outro")
            brilho = None
            for c in ("bright_value_v2", "bright_value"):
                if isinstance(st.get(c), (int, float)):
                    escala = 1000 if c.endswith("v2") else 255
                    brilho = round(st[c] * 100 / escala)
                    break
            temp = st.get("temp_set")
            dv = Dispositivo(id=f"tuya:{d['id']}", origem="tuya", nome=str(d.get("name") or "Aparelho Tuya"),
                             tipo=tipo, ligado=bool(st[chave]) if chave else None, online=bool(d.get("online", True)),
                             brilho=brilho, temp=int(temp) if isinstance(temp, (int, float)) and temp < 60 else None)
            dv._st = st   # type: ignore[attr-defined]
            out.append(dv)
        return out

    async def mandar(self, d: Dispositivo, comandos: list[dict[str, Any]]) -> None:
        tid = d.id.split(":", 1)[1]
        if not re.fullmatch(r"[A-Za-z0-9_-]+", tid):
            raise ErroTuya("aparelho inválido")
        await self.pedir("POST", f"/v1.0/devices/{tid}/commands", {"commands": comandos})
        self._lido = float("-inf")

    async def ligar(self, d: Dispositivo, ligado: bool) -> None:
        st = getattr(d, "_st", {}) or {}
        chave = next((c for c in CHAVES_LIGA if c in st), "switch_led" if d.tipo == "luz" else "switch")
        await self.mandar(d, [{"code": chave, "value": bool(ligado)}])

    async def brilho(self, d: Dispositivo, pct: int) -> None:
        st = getattr(d, "_st", {}) or {}
        if "bright_value" in st and "bright_value_v2" not in st:
            cmd = [{"code": "bright_value", "value": max(25, round(pct * 255 / 100))}]
        else:
            cmd = [{"code": "bright_value_v2", "value": max(10, round(pct * 1000 / 100))}]
        await self.mandar(d, [{"code": "switch_led", "value": True}] + cmd)

    async def temperatura(self, d: Dispositivo, graus: int) -> None:
        await self.mandar(d, [{"code": "temp_set", "value": int(graus)}])


conta = Tuya()
