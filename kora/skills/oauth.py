"""Login com OAuth (Spotify, Google) para as skills: PKCE, o "state" que liga a volta do login ao
pedido certo, e os tokens guardados só neste computador (.kora/, arquivo 0600, nunca no git
e nunca devolvidos ao navegador)."""
from __future__ import annotations

import base64
import hashlib
import secrets
import time
from typing import Any

from .. import dados

VALIDADE_LOGIN_S = 600
_pendentes: dict[str, dict[str, Any]] = {}


def novo_login(skill_id: str, redirect: str, **extra: Any) -> tuple[str, str]:
    """Devolve (state, code_challenge) e guarda o verificador até a volta do login.
    `extra` fica guardado junto (ex.: o endereço do Home Assistant)."""
    agora = time.time()
    for k in [k for k, v in _pendentes.items() if agora - v["ts"] > VALIDADE_LOGIN_S]:
        _pendentes.pop(k, None)
    verificador = secrets.token_urlsafe(64)[:96]
    desafio = base64.urlsafe_b64encode(hashlib.sha256(verificador.encode()).digest()).decode().rstrip("=")
    state = secrets.token_urlsafe(24)
    _pendentes[state] = {"skill": skill_id, "verificador": verificador, "redirect": redirect, "ts": agora, **extra}
    return state, desafio


def volta_do_login(skill_id: str, state: str) -> dict[str, Any]:
    """O login que este state abriu. Erro se não for desta skill, já usado ou velho demais."""
    p = _pendentes.pop(state or "", None)
    if not p or p["skill"] != skill_id or time.time() - p["ts"] > VALIDADE_LOGIN_S:
        raise RuntimeError("login expirado ou de outra aba. Tente conectar de novo.")
    return p


class Tokens:
    def __init__(self, arquivo: str) -> None:
        self.arquivo = arquivo

    def ler(self) -> dict[str, Any]:
        d = dados.ler(self.arquivo, {})
        return d if isinstance(d, dict) else {}

    def guardar_resposta(self, j: dict[str, Any]) -> None:
        """Resposta do servidor de tokens. A renovação às vezes não manda refresh_token: mantém o antigo.
        Outras chaves já guardadas (nome da conta, endereço) continuam."""
        atual = self.ler()
        atual.update({"access_token": j["access_token"],
                      "refresh_token": j.get("refresh_token") or atual.get("refresh_token", ""),
                      "expira": time.time() + int(j.get("expires_in") or 3600) - 60})
        dados.gravar(self.arquivo, atual)

    def guardar(self, **campos: Any) -> None:
        """Junta campos extras (ex.: conta="Augusto") ao que já está guardado."""
        atual = self.ler()
        atual.update(campos)
        dados.gravar(self.arquivo, atual)

    def apagar(self) -> None:
        try:
            dados.caminho(self.arquivo).unlink()
        except FileNotFoundError:
            pass

    def conectado(self) -> bool:
        return bool(self.ler().get("refresh_token"))

    def valido(self) -> str:
        d = self.ler()
        return d.get("access_token", "") if d.get("expira", 0) > time.time() else ""
