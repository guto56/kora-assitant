"""MCP bridge: connects to MCP servers listed in mcp_servers.json and
registers each of their tools in the registry, tagged with the server's
keywords. The router then exposes an MCP tool to the LLM only when the
utterance matches, so 5 or 500 MCP tools cost the same per command.

mcp_servers.json:
{
  "servers": {
    "spotify": {
      "url": "http://localhost:9000/mcp",              // Streamable HTTP
      "keywords": ["musica", "toca", "spotify", "playlist"]
    },
    "arquivos": {
      "command": "npx", "args": ["-y", "@modelcontextprotocol/server-filesystem", "/Users/guto/Documents"],
      "keywords": ["arquivo", "documento", "pasta"],
      "tools": ["read_file", "list_directory"]          // optional allow-list
    }
  }
}

Needs the optional package:  pip install mcp
"""
from __future__ import annotations

import asyncio
import json
import logging
from contextlib import AsyncExitStack
from typing import Any

from .. import config
from ..registry import Tool, registry

log = logging.getLogger("kora.mcp")

_stack: AsyncExitStack | None = None
_clients: dict[str, Any] = {}


def _result_text(result: Any) -> str:
    parts = []
    for c in getattr(result, "content", None) or []:
        txt = getattr(c, "text", None)
        if txt:
            parts.append(txt)
    text = "\n".join(parts).strip() or "OK."
    if getattr(result, "is_error", False) or getattr(result, "isError", False):
        text = "Erro: " + text
    return text[:1500]


def _make_handler(server: str, tool_name: str):
    async def handler(args: dict[str, Any]) -> str:
        client = _clients.get(server)
        if client is None:
            return f"Servidor MCP {server} desconectado."
        result = await asyncio.wait_for(client.call_tool(tool_name, args), timeout=20)
        return _result_text(result)
    return handler


async def _connect(name: str, spec: dict[str, Any]) -> None:
    from mcp.client.client import Client  # optional dependency
    from mcp.client.stdio import StdioServerParameters

    if spec.get("url"):
        target: Any = spec["url"]
    else:
        target = StdioServerParameters(command=spec["command"], args=spec.get("args", []),
                                       env=spec.get("env"), cwd=spec.get("cwd"))
    assert _stack is not None
    client = await _stack.enter_async_context(Client(target))
    _clients[name] = client
    allow = set(spec.get("tools") or [])
    listed = await client.list_tools()
    count = 0
    for t in listed.tools:
        if allow and t.name not in allow:
            continue
        schema = getattr(t, "input_schema", None) or getattr(t, "inputSchema", None) or {"type": "object", "properties": {}}
        # Each tool gets the server keywords plus words from its own name.
        kws = list(spec.get("keywords", [])) + [w for w in t.name.lower().replace("-", "_").split("_") if len(w) > 3]
        registry.register(Tool(
            name=f"{name}__{t.name}"[:64],
            description=(t.description or t.name)[:300],
            parameters=schema,
            handler=_make_handler(name, t.name),
            keywords=kws,
            group=f"mcp:{name}",
            priority=spec.get("priority", 0),
        ))
        count += 1
    log.info("MCP %s: %d tools", name, count)


async def start() -> None:
    global _stack
    path = config.MCP_FILE
    if not path.exists():
        return
    try:
        dados = json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        log.error("mcp_servers.json invalid: %s", exc)
        return
    servers = dados.get("servers", {}) if isinstance(dados, dict) else None
    if not isinstance(servers, dict):
        log.error("mcp_servers.json invalid: \"servers\" precisa ser um objeto")
        return
    try:
        import mcp  # noqa: F401
    except ImportError:
        log.error("mcp_servers.json found but package 'mcp' missing: pip install mcp")
        return
    _stack = AsyncExitStack()
    for name, spec in servers.items():
        if not isinstance(spec, dict):
            log.error("MCP %s ignorado: formato errado", name)
            continue
        if spec.get("disabled"):
            continue
        try:
            await asyncio.wait_for(_connect(name, spec), timeout=20)
        except Exception as exc:
            log.error("MCP %s failed: %s", name, exc)


async def stop() -> None:
    global _stack
    _clients.clear()
    if _stack:
        try:
            await _stack.aclose()
        except Exception:
            pass
        _stack = None
