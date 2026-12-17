"""Tool registry: every capability (built-in, Home Assistant, webhook, MCP)
registers here with its own trigger keywords. The router picks only the
tools whose keywords match the utterance, so the LLM never sees the full
catalog and the system prompt never grows with new integrations.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from .text import norm

log = logging.getLogger("kora.registry")

Handler = Callable[[dict[str, Any]], Awaitable[str]]


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]
    handler: Handler
    keywords: list[str] = field(default_factory=list)  # word stems, matched as prefixes
    group: str = "core"  # e.g. "ha", "webhook", "mcp:spotify"
    priority: int = 0  # tie breaker when more tools match than the cap
    # True: the tool result is spoken as the final answer, skipping the
    # second LLM round trip (e.g. "Pronto." after a device command).
    speak_result: bool = False

    def schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters or {"type": "object", "properties": {}},
            },
        }

    def score(self, words: list[str]) -> int:
        hits = 0
        for kw in self.keywords:
            k = norm(kw)
            if " " in k:
                hits += 2 if k in " ".join(words) else 0
            elif any(w.startswith(k) for w in words):
                hits += 1
        return hits


class Registry:
    def __init__(self) -> None:
        self.tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        if tool.name in self.tools:
            log.warning("tool %s replaced", tool.name)
        self.tools[tool.name] = tool

    def unregister_group(self, group: str) -> None:
        for name in [n for n, t in self.tools.items() if t.group == group]:
            del self.tools[name]

    def get(self, name: str) -> Tool | None:
        return self.tools.get(name)

    def select(self, text: str, limit: int) -> list[Tool]:
        words = norm(text).split()
        scored = [(t.score(words), t.priority, t) for t in self.tools.values()]
        scored = [s for s in scored if s[0] > 0]
        scored.sort(key=lambda s: (s[0], s[1]), reverse=True)
        return [t for _, _, t in scored[:limit]]

    def search(self, query: str, limit: int = 5) -> list[Tool]:
        """Looser search over names and descriptions (used by the meta-tool)."""
        q = set(norm(query).split())
        ranked = []
        for t in self.tools.values():
            hay = set(norm(f"{t.name.replace('_', ' ')} {t.description} {' '.join(t.keywords)}").split())
            overlap = sum(1 for w in q for h in hay if len(w) > 2 and h.startswith(w[:5]))
            if overlap:
                ranked.append((overlap, t))
        ranked.sort(key=lambda r: r[0], reverse=True)
        return [t for _, t in ranked[:limit]]

    async def call(self, name: str, args: dict[str, Any]) -> str:
        tool = self.tools.get(name)
        if not tool:
            return f"Ferramenta {name} não existe."
        try:
            return await tool.handler(args)
        except Exception as exc:  # a broken integration must not kill the turn
            log.exception("tool %s failed", name)
            return f"Erro em {name}: {exc}"


registry = Registry()
