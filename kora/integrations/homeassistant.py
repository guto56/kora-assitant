"""Home Assistant: entity cache, direct (no-LLM) commands and LLM tools.

Simple commands such as "acende a luz da sala" or "a cafeteira está ligada?"
are resolved locally against the cached entity names and run without any
LLM call. Anything ambiguous falls back to the LLM, which then gets only
the HA tools plus a short list of the entities most likely meant.
"""
from __future__ import annotations

import asyncio
import difflib
import logging
import re
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

import httpx

from .. import config, rede
from ..registry import Tool, registry
from ..text import norm, tokens

log = logging.getLogger("kora.ha")

CONTROLLABLE = {"light", "switch", "fan", "cover", "media_player", "climate", "input_boolean",
                "lock", "scene", "script", "automation", "vacuum", "humidifier"}
READABLE = CONTROLLABLE | {"sensor", "binary_sensor", "weather", "person", "device_tracker"}

DOMAIN_HINTS = {
    "luz": "light", "luzes": "light", "lampada": "light", "lampadas": "light", "abajur": "light", "led": "light",
    "tomada": "switch", "ventilador": "fan", "cortina": "cover", "persiana": "cover", "portao": "cover",
    "ar": "climate", "tv": "media_player", "televisao": "media_player", "som": "media_player",
    "cena": "scene", "fechadura": "lock", "aspirador": "vacuum", "temperatura": "sensor", "umidade": "sensor",
}

ON_RE = re.compile(r"^(?:pode )?(liga|ligar|ligue|acende|acender|acenda|ativa|ativar|ative|abre|abrir|abra|aciona|acionar|executa|executar|roda|rodar|tranca|trancar)\b(.*)")
OFF_RE = re.compile(r"^(?:pode )?(desliga|desligar|desligue|apaga|apagar|apague|desativa|desativar|desative|fecha|fechar|feche|destranca|destrancar)\b(.*)")
TOGGLE_RE = re.compile(r"^(?:pode )?(alterna|alternar|inverte)\b(.*)")
QUERY_RE = re.compile(r"(esta|ta|estao|tao|ficou)\s+(ligad|desligad|acesa|aceso|apagad|abert|fechad|trancad)|^(qual|quanto|como)\b.*\b(temperatura|umidade|estado|graus)")
QUERY_WORDS = {"esta", "ta", "estao", "tao", "ficou", "qual", "quanto", "quantos", "como", "e", "o", "estado"}
QUERY_PREFIXES = ("ligad", "desligad", "aces", "apagad", "abert", "fechad", "trancad")
PERCENT_RE = re.compile(r"\b(?:em|para|pra|a|no)?\s*(\d{1,3})\s*(?:%|por cento)")

VERB_DOMAIN_SERVICE = {
    ("cover", "on"): ("cover", "open_cover"), ("cover", "off"): ("cover", "close_cover"),
    ("lock", "on"): ("lock", "lock"), ("lock", "off"): ("lock", "unlock"),
    ("scene", "on"): ("scene", "turn_on"), ("script", "on"): ("script", "turn_on"),
    ("vacuum", "on"): ("vacuum", "start"), ("vacuum", "off"): ("vacuum", "return_to_base"),
}

STATE_PT = {"on": "ligado", "off": "desligado", "open": "aberto", "closed": "fechado",
            "locked": "trancado", "unlocked": "destrancado", "unavailable": "indisponível",
            "home": "em casa", "not_home": "fora de casa", "playing": "tocando", "paused": "pausado"}

# Confirmations in the masculine; _gender() turns them feminine when the name asks for it.
VERBS = {
    "default": {"on": "ligado", "off": "desligado", "toggle": "alternado"},
    "light": {"on": "aceso", "off": "apagado", "toggle": "alternado"},
    "cover": {"on": "aberto", "off": "fechado", "toggle": "alternado"},
    "lock": {"on": "trancado", "off": "destrancado", "toggle": "alternado"},
    "scene": {"on": "ativado", "off": "desativado", "toggle": "alternado"},
    "script": {"on": "ativado", "off": "desativado", "toggle": "alternado"},
    "vacuum": {"on": "ligado", "off": "voltando pra base", "toggle": "alternado"},
}
_FEMININE = {"luz", "tv", "tomada", "lampada", "televisao", "fechadura", "cortina", "persiana", "cena",
             "geladeira", "cafeteira", "maquina", "porta", "janela", "fita", "garagem", "rotina", "automacao"}


def _gender(word: str, name: str) -> str:
    """'Cafeteira desligado' -> 'Cafeteira desligada'. Simple heuristic on the first word of the name."""
    first = (norm(name).split() or [""])[0]
    feminine = first in _FEMININE or (first.endswith("a") and first not in {"dia", "sistema", "clima", "programa"}) \
        or first.endswith(("cao", "dade"))
    if feminine and word.endswith("ado") or feminine and word in ("aceso", "aberto"):
        return word[:-1] + "a"
    return word


@dataclass
class Entity:
    entity_id: str
    name: str
    domain: str
    state: str
    unit: str
    words: list[str]


class _Bearer(httpx.Auth):
    """Põe o token em cada pedido. Com login pelo Home Assistant o token vence e é renovado,
    então ele vem de uma função (provedor) em vez de ficar fixo no cliente."""

    def __init__(self, dono: "HomeAssistant") -> None:
        self.dono = dono

    async def async_auth_flow(self, request: httpx.Request):
        try:
            token = await self.dono.provedor() if self.dono.provedor else self.dono.token
        except Exception as exc:   # renovar falhou: vira erro de rede, que o resto do código já trata
            raise httpx.RequestError(f"sem acesso à casa: {exc}", request=request) from exc
        request.headers["Authorization"] = f"Bearer {token}"
        yield request


class HomeAssistant:
    def __init__(self) -> None:
        self.url = config.HA_URL
        self.token = config.HA_TOKEN
        self.provedor: Callable[[], Awaitable[str]] | None = None
        self.transporte: httpx.AsyncBaseTransport | None = None   # testes trocam por um falso
        self.http = self._client()
        self.entities: dict[str, Entity] = {}
        self.loaded_at = float("-inf")   # nunca leu (time.monotonic() é pequeno logo depois de ligar o computador)
        self._lock = asyncio.Lock()

    def _client(self) -> httpx.AsyncClient:
        return rede.cliente(
            base_url=self.url or "http://127.0.0.1", timeout=6.0, auth=_Bearer(self),
            limits=httpx.Limits(keepalive_expiry=120), transport=self.transporte,
        )

    @property
    def enabled(self) -> bool:
        return bool(self.url and (self.token or self.provedor))

    async def configurar(self, url: str, token: str, provedor: Callable[[], Awaitable[str]] | None = None) -> None:
        """Troca o endereço e o acesso sem reiniciar (menu Skills > Casa). `provedor` é a função que
        devolve um token válido quando a casa foi conectada pelo login do Home Assistant."""
        url, token = (url or "").strip().rstrip("/"), (token or "").strip()
        if (url, token, provedor) == (self.url, self.token, self.provedor):
            return
        old = self.http
        self.url, self.token, self.provedor = url, token, provedor
        self.http = self._client()
        self.entities, self.loaded_at = {}, float("-inf")
        try:
            await old.aclose()
        except Exception:
            pass
        register()
        if self.enabled:
            await self.refresh(force=True)

    async def testar(self) -> str:
        """"ok" ou o motivo do erro, em poucas palavras (aparece no cartão da skill)."""
        if not self.enabled:
            return "não conectada"
        try:
            resp = await self.http.get("/api/")
        except httpx.HTTPError as exc:
            return f"não respondeu ({exc.__class__.__name__})"
        if resp.status_code == 401:
            return "token recusado"
        if resp.status_code >= 400:
            return f"erro {resp.status_code}"
        return "ok"

    async def refresh(self, force: bool = False) -> None:
        if not self.enabled:
            return
        if not force and time.monotonic() - self.loaded_at < config.HA_REFRESH_SECONDS:
            return
        async with self._lock:
            try:
                resp = await self.http.get("/api/states")
                resp.raise_for_status()
            except httpx.HTTPError as exc:
                log.warning("HA refresh failed: %s", exc)
                return
            ents = {}
            for s in resp.json():
                eid = s["entity_id"]
                domain = eid.split(".", 1)[0]
                if domain not in READABLE:
                    continue
                attrs = s.get("attributes") or {}
                name = attrs.get("friendly_name") or eid.split(".", 1)[1].replace("_", " ")
                ents[eid] = Entity(eid, name, domain, s.get("state", ""), attrs.get("unit_of_measurement", ""),
                                   tokens(name) + tokens(eid.split(".", 1)[1].replace("_", " ")))
            self.entities = ents
            self.loaded_at = time.monotonic()
            log.info("HA: %d entities cached", len(ents))

    # ---------- matching ----------
    def rank(self, phrase: str, domains: set[str] | None = None) -> list[tuple[float, Entity]]:
        words = tokens(phrase)
        hint = next((DOMAIN_HINTS[w] for w in words if w in DOMAIN_HINTS), None)
        content = [w for w in words if w not in DOMAIN_HINTS] or words  # "abre o portão": the hint IS the name
        ranked = []
        for e in self.entities.values():
            if domains and e.domain not in domains:
                continue
            ew = set(e.words)
            overlap = sum(1 for w in content if w in ew or any(difflib.SequenceMatcher(None, w, x).ratio() > 0.85 for x in ew))
            score = overlap / max(len(content), 1)
            if hint and e.domain == hint:
                score += 0.35
            elif hint and hint != "sensor":
                score -= 0.2
            score += 0.15 * difflib.SequenceMatcher(None, " ".join(content), norm(e.name)).ratio()
            if score > 0.2:
                ranked.append((score, e))
        ranked.sort(key=lambda r: r[0], reverse=True)
        return ranked

    def confident(self, phrase: str, domains: set[str]) -> Entity | None:
        ranked = self.rank(phrase, domains)
        if not ranked:
            return None
        best = ranked[0][0]
        second = ranked[1][0] if len(ranked) > 1 else 0
        if best >= 0.9 and best - second >= 0.15:
            return ranked[0][1]
        return None

    def candidates_hint(self, text: str, limit: int = 8) -> str:
        ranked = self.rank(text) or [(0, e) for e in list(self.entities.values())[:limit]]
        lines = [f"{e.entity_id} ({e.name}): {e.state}{e.unit}" for _, e in ranked[:limit]]
        return "Entidades prováveis do Home Assistant:\n" + "\n".join(lines) if lines else ""

    # ---------- actions ----------
    async def call_service(self, domain: str, service: str, data: dict[str, Any]) -> str:
        resp = await self.http.post(f"/api/services/{domain}/{service}", json=data)
        if resp.status_code >= 400:
            return f"erro {resp.status_code}: {resp.text[:120]}"
        for st in resp.json() if resp.headers.get("content-type", "").startswith("application/json") else []:
            if st.get("entity_id") in self.entities:
                self.entities[st["entity_id"]].state = st.get("state", "")
        return "ok"

    async def get_state(self, entity_id: str) -> str:
        resp = await self.http.get(f"/api/states/{entity_id}")
        if resp.status_code >= 400:
            return f"erro {resp.status_code}"
        s = resp.json()
        unit = (s.get("attributes") or {}).get("unit_of_measurement", "")
        return f"{s.get('state')}{(' ' + unit) if unit else ''}"

    async def try_direct(self, text: str) -> str | None:
        """Handles clear on/off/query commands without the LLM. None = not handled."""
        if not self.enabled:
            return None
        await self.refresh()
        if not self.entities:
            return None
        t = norm(text)

        for regex, action in ((ON_RE, "on"), (OFF_RE, "off"), (TOGGLE_RE, "toggle")):
            m = regex.match(t)
            if not m:
                continue
            target = m.group(2)
            pct = PERCENT_RE.search(target)
            if pct:
                target = target[: pct.start()] + target[pct.end():]
            if re.search(r"\btodas? as? (luzes|lampadas)\b", t):
                return await self._all_lights(action, target)
            ent = self.confident(target, CONTROLLABLE)
            if not ent:
                return None
            domain, service = VERB_DOMAIN_SERVICE.get(
                (ent.domain, action), ("homeassistant", {"on": "turn_on", "off": "turn_off", "toggle": "toggle"}[action]))
            data: dict[str, Any] = {"entity_id": ent.entity_id}
            if pct and ent.domain == "light" and action == "on":
                domain, service = "light", "turn_on"
                data["brightness_pct"] = max(1, min(100, int(pct.group(1))))
            res = await self.call_service(domain, service, data)
            if res != "ok":
                return f"Não consegui: {res}."
            if "brightness_pct" in data:
                return f"{ent.name} em {data['brightness_pct']} por cento."
            words = VERBS.get(ent.domain, VERBS["default"])
            return f"{ent.name} {_gender(words[action], ent.name)}."

        if QUERY_RE.search(t):
            # Drop the question words so only the device name is matched ("a cafeteira está ligada?").
            target = " ".join(w for w in t.split() if w not in QUERY_WORDS and not w.startswith(QUERY_PREFIXES))
            ent = self.confident(target, READABLE)
            if not ent:
                return None
            state = await self.get_state(ent.entity_id)
            value, _, unit = state.partition(" ")
            spoken = _gender(STATE_PT.get(value, value), ent.name)
            if unit:
                unit = {"°C": "graus", "%": "por cento"}.get(unit, unit)
            return f"{ent.name}: {spoken}{(' ' + unit) if unit else ''}."
        return None

    async def _all_lights(self, action: str, rest: str) -> str | None:
        rest_words = [w for w in tokens(rest) if w not in ("todas", "todos", "luzes", "lampadas")]
        lights = [e for e in self.entities.values() if e.domain == "light"
                  and (not rest_words or any(w in e.words for w in rest_words))]
        if not lights:
            return None
        service = {"on": "turn_on", "off": "turn_off", "toggle": "toggle"}[action]
        res = await self.call_service("light", service, {"entity_id": [e.entity_id for e in lights]})
        if res != "ok":
            return f"Não consegui: {res}."
        return f"{len(lights)} luzes {'acesas' if action == 'on' else 'apagadas' if action == 'off' else 'alternadas'}."


ha = HomeAssistant()

HA_KEYWORDS = ["luz", "luzes", "lampada", "acend", "apag", "liga", "deslig", "tomada", "ventilador", "ar condicionado",
               "temperatura", "umidade", "sensor", "cortina", "persiana", "portao", "fechadura", "tranc", "cena",
               "tv", "televisao", "aspirador", "casa", "quarto", "sala", "cozinha", "banheiro", "varanda", "garagem"]


async def _tool_service(args: dict[str, Any]) -> str:
    data = dict(args.get("data") or {})
    data["entity_id"] = args["entity_id"]
    res = await ha.call_service(args["domain"], args["service"], data)
    return "Pronto." if res == "ok" else f"Não consegui: {res}."


async def _tool_state(args: dict[str, Any]) -> str:
    return await ha.get_state(args["entity_id"])


def register() -> None:
    registry.unregister_group("ha")
    if not ha.enabled:
        log.info("HA disabled (HA_URL/HA_TOKEN empty)")
        return
    registry.register(Tool(
        name="ha_servico",
        description="Chama serviço do Home Assistant (ex.: light.turn_on, cover.open_cover, climate.set_temperature).",
        parameters={"type": "object", "properties": {
            "domain": {"type": "string"}, "service": {"type": "string"},
            "entity_id": {"type": "string"},
            "data": {"type": "object", "description": "Extras, ex.: brightness_pct, temperature"},
        }, "required": ["domain", "service", "entity_id"]},
        handler=_tool_service, keywords=HA_KEYWORDS, group="ha", priority=5, speak_result=True,
    ))
    registry.register(Tool(
        name="ha_estado",
        description="Lê o estado atual de uma entidade do Home Assistant.",
        parameters={"type": "object", "properties": {"entity_id": {"type": "string"}}, "required": ["entity_id"]},
        handler=_tool_state, keywords=HA_KEYWORDS + ["esta", "estado", "aberto", "ligado"], group="ha", priority=4,
    ))
