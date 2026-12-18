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

from .. import config, rede
from ..registry import Tool, registry

log = logging.getLogger("kora.webhooks")

http = rede.cliente(timeout=8.0)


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
        dados = json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        log.error("tools.json invalid: %s", exc)
        return
    entries = dados.get("tools", []) if isinstance(dados, dict) else []
    if not isinstance(entries, list):
        log.error("tools.json invalid: \"tools\" precisa ser uma lista")
        return
    count = 0
    for e in entries:
        # uma entrada com formato errado é pulada: não pode impedir a Kora de ligar
        if not isinstance(e, dict) or not isinstance(e.get("name"), str) or not e["name"].strip():
            log.error("tools.json: entrada sem \"name\" ignorada")
            continue
        kws = e.get("keywords", [])
        registry.register(Tool(
            name=e["name"],
            description=str(e.get("description") or e["name"]),
            parameters=e.get("parameters") if isinstance(e.get("parameters"), dict) else {"type": "object", "properties": {}},
            handler=_make_handler(_expand(str(e.get("url") or "")), str(e.get("method") or "POST").upper(), e["name"],
                                  e.get("reply")),
            keywords=[str(k) for k in kws] if isinstance(kws, list) else [],
            group="webhook",
            priority=e.get("priority", 0) if isinstance(e.get("priority", 0), (int, float)) else 0,
            speak_result=bool(e.get("reply")),
        ))
        count += 1
    log.info("tools.json: %d tools", count)
