"""Webhook / n8n tools.

Each automation lives in tools.json with its own keywords, so adding one
never touches code or the system prompt. Example entry:

{
  "name": "avisar_familia",
  "description": "Manda mensagem no grupo da família.",
  "keywords": ["avisa", "familia", "mensagem"],
  "url": "${WEBHOOK_N8N_URL}",            // env vars are expanded
  "method": "POST",
  "parameters": {"type": "object", "properties": {"mensagem": {"type": "string"}}, "required": ["mensagem"]},
  "reply": "Aviso enviado."              // optional fixed reply, skips the 2nd LLM call
}
"""
from __future__ import annotations

import json
import logging
import os
import re
from typing import Any

import httpx

from .. import config
from ..registry import Tool, registry

log = logging.getLogger("kora.webhooks")

http = httpx.AsyncClient(timeout=8.0, limits=httpx.Limits(keepalive_expiry=120))


def _expand(value: str) -> str:
    return re.sub(r"\$\{(\w+)\}", lambda m: os.getenv(m.group(1), ""), value)


def _make_handler(url: str, method: str, action: str, fixed_reply: str | None):
    async def handler(args: dict[str, Any]) -> str:
        if not url:
            return "Webhook sem URL configurada."
        payload = {"acao": action, **args}
        resp = await http.request(method, url, json=payload)
        if resp.status_code >= 400:
            return f"Falhou ({resp.status_code})."
        if fixed_reply:
            return fixed_reply
        text = resp.text.strip()
        return text[:400] if text else "Enviado."
    return handler


def register() -> None:
    if config.WEBHOOK_N8N_URL:
        async def generic(args: dict[str, Any]) -> str:
            resp = await http.post(config.WEBHOOK_N8N_URL,
                                   json={"acao": args.get("acao"), "payload": args.get("payload", {})})
            return "Enviado." if resp.status_code < 400 else f"Falhou ({resp.status_code})."
        registry.register(Tool(
            name="disparar_automacao",
            description="Dispara automação genérica no n8n.",
            parameters={"type": "object", "properties": {
                "acao": {"type": "string"}, "payload": {"type": "object"}}, "required": ["acao"]},
            handler=generic, keywords=["automacao", "n8n", "webhook", "dispara"], group="webhook",
        ))

    path = config.TOOLS_FILE
    if not path.exists():
        return
    try:
        entries = json.loads(path.read_text()).get("tools", [])
    except (OSError, json.JSONDecodeError) as exc:
        log.error("tools.json invalid: %s", exc)
        return
    for e in entries:
        url = _expand(e.get("url", ""))
        registry.register(Tool(
            name=e["name"],
            description=e.get("description", e["name"]),
            parameters=e.get("parameters") or {"type": "object", "properties": {}},
            handler=_make_handler(url, e.get("method", "POST").upper(), e["name"], e.get("reply")),
            keywords=e.get("keywords", []),
            group="webhook",
            priority=e.get("priority", 0),
            speak_result=bool(e.get("reply")),
        ))
    log.info("tools.json: %d tools", len(entries))
