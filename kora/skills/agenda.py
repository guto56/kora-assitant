"""Google Agenda da própria Kora (só leitura): "o que eu tenho hoje?", "qual meu próximo
compromisso?" e os compromissos da rotina de bom dia.

Quem usa só aperta "Conectar" e autoriza na conta Google. O cliente OAuth da Kora
(GOOGLE_CLIENT_ID/SECRET no .env) é configurado uma vez pelo dono (README). Login com OAuth +
PKCE; o token fica só neste computador (.kora/).
"""
from __future__ import annotations

import logging
import re
from datetime import date, datetime, timedelta
from typing import Any
from urllib.parse import urlencode

import httpx

from .. import config, rede
from ..text import now
from . import INDISPONIVEL, Ajuste, Ctx, Resposta, Skill
from .oauth import Tokens, novo_login, volta_do_login

log = logging.getLogger("kora.agenda")

AUTORIZAR = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOGAR = "https://oauth2.googleapis.com/revoke"
AGENDA = "https://www.googleapis.com/calendar/v3/calendars/primary"
EVENTOS = AGENDA + "/events"
ESCOPO = "https://www.googleapis.com/auth/calendar.readonly"

NAO_CONECTADA = "A Google Agenda ainda não está conectada. Dá pra conectar no menu Skills."
FALHOU = "Não consegui ver a agenda agora."

_http = rede.cliente(timeout=httpx.Timeout(6.0, connect=4.0))  # TLS compartilhado (kora/rede.py)
tokens = Tokens("google.json")

_DIA = r"(hoje|pra hoje|amanha|pra amanha|depois de amanha)"
_CONSULTA = re.compile(
    rf"\b((o que|que|oque) (eu )?(tenho|tem|vou ter|ha)( (na|em) (minha )?agenda)?( {_DIA})|"
    rf"(minha )?agenda( de| pra| para)? {_DIA}|(meus )?(compromissos|eventos|reunioes)( de| pra| para)? {_DIA}|"
    rf"o que tem na (minha )?agenda|(tenho|tem) (algum |alguma )?(compromisso|reuniao|evento)( {_DIA})?|"
    rf"como (ta|esta) (a )?minha agenda)\b")
_PROXIMO = re.compile(r"\b(meu |minha |o |a )?(proximo|proxima) (compromisso|evento|reuniao)\b|\bqual (e )?(o |a )?meu proximo\b")


def _hora(dt: datetime) -> str:
    if dt.minute == 0:
        return "à 1 hora" if dt.hour == 1 else ("à meia-noite" if dt.hour == 0 else
                                               "ao meio-dia" if dt.hour == 12 else f"às {dt.hour} horas")
    return f"à {dt.hour}:{dt.minute:02d}" if dt.hour in (0, 1) else f"às {dt.hour}:{dt.minute:02d}"


def _inicio(ev: dict[str, Any]) -> tuple[datetime | None, bool]:
    s = ev.get("start") or {}
    if s.get("dateTime"):
        return datetime.fromisoformat(s["dateTime"].replace("Z", "+00:00")).astimezone(config.tz()), False
    if s.get("date"):
        d = date.fromisoformat(s["date"])
        return datetime(d.year, d.month, d.day, tzinfo=config.tz()), True
    return None, False


def descreve(ev: dict[str, Any]) -> str:
    nome = (ev.get("summary") or "um compromisso").strip()
    ini, dia_todo = _inicio(ev)
    if not ini:
        return nome
    return f"{nome}, o dia todo" if dia_todo else f"{nome} {_hora(ini)}"


def juntar(partes: list[str]) -> str:
    return partes[0] if len(partes) == 1 else ", ".join(partes[:-1]) + " e " + partes[-1]


def frase_do_dia(eventos: list[dict[str, Any]], quando: str = "Hoje") -> str:
    if not eventos:
        return f"{quando} você não tem nenhum compromisso na agenda."
    if len(eventos) == 1:
        return f"{quando} você tem {descreve(eventos[0])}."
    mais = f", e mais {len(eventos) - 5}" if len(eventos) > 5 else ""
    return f"{quando} você tem {len(eventos)} compromissos: {juntar([descreve(e) for e in eventos[:5]])}{mais}."


class Agenda(Skill):
    id = "agenda"
    nome = "Google Agenda"
    descricao = "Lê seus compromissos da Google Agenda (só leitura). Também entram na rotina de bom dia."
    exemplos = ["Kora, o que eu tenho hoje?", "Kora, qual meu próximo compromisso?", "Kora, minha agenda de amanhã"]
    ordem = 55
    conta = "oauth"
    ajustes = [
        Ajuste("client_id", "Client ID do Google", env="GOOGLE_CLIENT_ID", oculto=True),
        Ajuste("client_secret", "Client secret do Google", tipo="senha", env="GOOGLE_CLIENT_SECRET", oculto=True),
    ]

    def _configurada(self) -> bool:
        return bool(self.ajuste("client_id") and self.ajuste("client_secret"))

    def reconhece(self, ctx: Ctx) -> bool:
        return bool(_CONSULTA.search(ctx.t) or _PROXIMO.search(ctx.t))

    async def responder(self, ctx: Ctx) -> Resposta | None:
        t = ctx.t
        if not self.reconhece(ctx):
            return None
        if not self.pronta():
            return Resposta(NAO_CONECTADA)
        try:
            if _PROXIMO.search(t):
                evs = await self.eventos(now(), now() + timedelta(days=30), 1)
                if not evs:
                    return Resposta("Você não tem nenhum compromisso nos próximos 30 dias.")
                ini, _ = _inicio(evs[0])
                dia = ini.date() if ini else now().date()
                delta = (dia - now().date()).days
                quando = "hoje" if delta <= 0 else "amanhã" if delta == 1 else \
                    ["segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo"][dia.weekday()] if delta < 7 \
                    else f"dia {dia.day}/{dia.month:02d}"
                return Resposta(f"Seu próximo compromisso é {descreve(evs[0])}, {quando}.")
            delta = 2 if "depois de amanha" in t else 1 if "amanha" in t else 0
            dia = now().date() + timedelta(days=delta)
            ini = datetime(dia.year, dia.month, dia.day, tzinfo=config.tz())
            evs = await self.eventos(ini if delta else now(), ini + timedelta(days=1))
            return Resposta(frase_do_dia(evs, ["Hoje", "Amanhã", "Depois de amanhã"][delta]).replace(
                "Hoje você tem", "Hoje ainda tem" if not delta and evs else "Hoje você tem"))
        except Exception:
            log.warning("agenda falhou", exc_info=True)
            return Resposta(FALHOU)

    # ---------- Google
    def pronta(self) -> bool:
        return self._configurada() and tokens.conectado()

    async def _token(self) -> str:
        valido = tokens.valido()
        if valido:
            return valido
        d = tokens.ler()
        r = await _http.post(TOKEN_URL, data={"grant_type": "refresh_token", "refresh_token": d.get("refresh_token", ""),
                                              "client_id": self.ajuste("client_id"),
                                              "client_secret": self.ajuste("client_secret")})
        if r.status_code >= 400:
            raise RuntimeError(f"renovar token do Google: HTTP {r.status_code}")
        tokens.guardar_resposta(r.json())
        return tokens.valido()

    async def eventos(self, de: datetime, ate: datetime, maximo: int = 20) -> list[dict[str, Any]]:
        r = await _http.get(EVENTOS, headers={"Authorization": f"Bearer {await self._token()}"}, params={
            "timeMin": de.isoformat(), "timeMax": ate.isoformat(), "singleEvents": "true",
            "orderBy": "startTime", "maxResults": maximo})
        r.raise_for_status()
        return [e for e in r.json().get("items") or [] if e.get("status") != "cancelled"]

    async def hoje(self) -> list[dict[str, Any]] | None:
        """Compromissos que ainda faltam hoje, para o bom dia. None se não está conectada ou falhou."""
        if not (self.ativa() and self.pronta()):
            return None
        agora = now()
        fim = (agora + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        try:
            return await self.eventos(agora, fim)
        except Exception:
            log.warning("agenda: falhou no bom dia", exc_info=True)
            return None

    # ---------- menu
    def conectada(self) -> bool | None:
        return tokens.conectado()

    def disponivel(self) -> bool:
        return self._configurada()

    def conta_nome(self) -> str:
        return str(tokens.ler().get("conta") or "")

    def status(self):
        if not self._configurada():
            return {"pronta": False, "texto": INDISPONIVEL}
        if not tokens.conectado():
            return {"pronta": False, "texto": "Conecte sua conta Google (a Kora só lê a agenda)."}
        return {"pronta": True, "texto": "Conectada (só leitura)."}

    async def conectar(self, base_url: str, extra: dict[str, Any] | None = None) -> str:
        if not self._configurada():
            raise RuntimeError(INDISPONIVEL)
        redirect = f"{base_url}/oauth/{self.id}/callback"
        state, desafio = novo_login(self.id, redirect)
        return AUTORIZAR + "?" + urlencode({
            "client_id": self.ajuste("client_id"), "response_type": "code", "redirect_uri": redirect,
            "scope": ESCOPO, "access_type": "offline", "prompt": "consent", "state": state,
            "code_challenge_method": "S256", "code_challenge": desafio})

    async def callback(self, code: str, state: str, base_url: str) -> None:
        p = volta_do_login(self.id, state)
        r = await _http.post(TOKEN_URL, data={
            "grant_type": "authorization_code", "code": code, "redirect_uri": p["redirect"],
            "client_id": self.ajuste("client_id"), "client_secret": self.ajuste("client_secret"),
            "code_verifier": p["verificador"]})
        if r.status_code >= 400:
            log.warning("google recusou o login: HTTP %s %s", r.status_code, r.text[:200])
            raise RuntimeError("o Google não aceitou o login. Tente de novo.")
        j = r.json()
        if not j.get("refresh_token"):
            raise RuntimeError("o Google não mandou o acesso permanente. Tire o acesso da Kora em "
                               "myaccount.google.com/permissions e conecte de novo.")
        tokens.guardar_resposta(j)
        try:   # o id da agenda principal é o e-mail da conta: vira o "Conectado como ..."
            r = await _http.get(AGENDA, headers={"Authorization": f"Bearer {await self._token()}"})
            if r.status_code == 200:
                tokens.guardar(conta=r.json().get("id") or "")
        except Exception:
            log.warning("agenda: não leu o nome da conta", exc_info=True)

    async def desconectar(self) -> None:
        refresh = tokens.ler().get("refresh_token")
        tokens.apagar()
        if refresh:   # tira o acesso da Kora na conta Google também (se falhar, o token local já sumiu)
            try:
                await _http.post(REVOGAR, data={"token": refresh})
            except Exception:
                log.warning("agenda: revogar falhou", exc_info=True)


SKILL = Agenda()
