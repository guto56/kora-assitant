"""Primary engine: decides, per utterance, the cheapest path that answers it.

  1. Local intents      — clock/date/etc. Pure Python, ~0 ms, no tokens.
  2. Direct integrations — clear Home Assistant commands, matched against
                           cached entity names. One HTTP call, no tokens.
  3. LLM + routed tools  — only the tools whose keywords match the text are
                           sent (capped), plus short per-integration context.
                           Nothing matched: plain chat, no tool schemas at all,
                           except a tiny meta-tool that can look tools up.

The system prompt stays fixed and short, so it is cached by providers.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from . import config
from .integrations.homeassistant import ha
from .registry import Tool, registry
from .text import data_extenso, hora_falada, norm, now

SYSTEM_PROMPT = (
    "Você é Kora, assistente de voz doméstica. Fale em pt-BR natural, sem markdown, listas, "
    "emojis ou URLs: o texto vira áudio. Seja precisa: se não souber ou não tiver certeza, diga. "
    "Use ferramentas só quando o pedido exigir; depois confirme em poucas palavras. Nunca diga que "
    "fez uma ação sem ter usado uma ferramenta. Se faltar informação, pergunte de forma breve."
)

# Tamanho da resposta, como a Alexa: curta por padrão (cabe num fôlego, a resposta primeiro),
# longa só quando a pessoa pede explicação, passo a passo ou receita.
STYLE_SHORT = (
    "Responda curto: comece direto pela resposta, em 1 ou 2 frases que caibam num fôlego. "
    "Sem introdução, sem repetir a pergunta e sem detalhes que não pediram."
)
STYLE_LONG = (
    "A pessoa pediu explicação, passo a passo ou receita: pode falar mais, até umas 10 frases "
    "curtas, uma ideia por frase, começando pelo essencial. Em receitas e instruções, diga primeiro "
    "o que vai precisar numa frase e depois os passos em ordem, com palavras como primeiro, depois "
    "e por último. Se for muito longo, faça a primeira parte e pergunte se quer continuar."
)

_LONG_RE = re.compile(
    r"\b(explic\w*|detalh\w*|passo a passo|receita\w*|ingredientes|tutorial|ensin\w*|"
    r"como (eu )?(faco|faz|fazer|preparo|preparar|prepara|monto|montar|instalo|instalar|funciona)|"
    r"(conta|conte|contar) (uma|a) historia|fala mais|fale mais|mais detalhes|me conta tudo|"
    r"(resposta|responde|responda|fala|fale) (completa|completo|com calma|direito))\b"
)


def wants_long(text: str) -> bool:
    """A pessoa pediu uma resposta longa? ("explica", "passo a passo", "receita de bolo"...)"""
    return bool(_LONG_RE.search(norm(text)))


@dataclass
class Route:
    kind: str  # "local" | "direct" | "llm"
    reply: str | None = None
    tools: list[Tool] = field(default_factory=list)
    context: list[str] = field(default_factory=list)


# ---------- 1. local intents ----------
LocalHandler = Callable[[str, list[dict[str, str]]], Awaitable[str | None]]
_LOCAL: list[tuple[re.Pattern[str], LocalHandler]] = []


def local_intent(pattern: str):
    def deco(fn: LocalHandler) -> LocalHandler:
        _LOCAL.append((re.compile(pattern), fn))
        return fn
    return deco


@local_intent(r"^(que|q) ?horas?( (sao|e))?( agora)?$|^(me )?(diz|fala) (as|a) horas?$|^horas?$")
async def _hora(_t, _h):
    dt = now()
    if dt.hour == 0 and dt.minute == 0:
        return "É meia-noite."
    if dt.minute == 0:
        return "É uma hora." if dt.hour == 1 else f"São {dt.hour} horas."
    return f"Agora é {hora_falada(dt)}." if dt.hour in (0, 1) else f"Agora são {hora_falada(dt)}."


@local_intent(r"^(que|qual) (dia|data) (e|eh) hoje$|^(qual )?(a )?data de hoje$|^hoje e (que|qual) dia$|^que dia (e )?hoje$")
async def _data(_t, _h):
    return f"Hoje é {data_extenso()}."


@local_intent(r"^(que|qual) dia da semana (e )?hoje$")
async def _semana(_t, _h):
    return f"Hoje é {data_extenso().split(',')[0]}."


@local_intent(r"^(repete|repita|fala de novo|o que voce disse)$")
async def _repete(_t, history):
    for msg in reversed(history):
        if msg.get("role") == "assistant" and msg.get("content"):
            return msg["content"]
    return "Ainda não falei nada."


# ---------- meta-tool: lets the LLM pull tools that keywords missed ----------
def search_tools(query: str) -> tuple[list[Tool], str]:
    """Used by the turn loop: found tools are added to the next LLM call."""
    found = [t for t in registry.search(query) if t.group != "meta"]
    if not found:
        return [], "Nenhuma ferramenta encontrada."
    return found, "Disponíveis agora: " + "; ".join(f"{t.name}: {t.description}" for t in found)


async def _meta_placeholder(_args: dict[str, Any]) -> str:
    return "Use o resultado da busca."


META_TOOL = Tool(
    name="buscar_ferramentas",
    description="Procura ferramentas extras (casa, automações, apps) quando o pedido exige uma ação que você não tem.",
    parameters={"type": "object", "properties": {"consulta": {"type": "string"}}, "required": ["consulta"]},
    handler=_meta_placeholder,
    group="meta",
)


async def route(text: str, history: list[dict[str, str]]) -> Route:
    t = norm(text)
    for pattern, handler in _LOCAL:
        if pattern.search(t):
            reply = await handler(t, history)
            if reply:
                return Route("local", reply=reply)

    direct = await ha.try_direct(text)
    if direct:
        return Route("direct", reply=direct)

    tools = [tool for tool in registry.select(text, config.MAX_TOOLS_PER_CALL) if tool.group != "meta"]
    context: list[str] = []
    if any(tool.group == "ha" for tool in tools):
        hint = ha.candidates_hint(text)
        if hint:
            context.append(hint)
    if not tools and len(registry.tools) > 1:
        tools = [META_TOOL]
    return Route("llm", tools=tools, context=context)


def build_messages(text: str, history: list[dict[str, str]], context: list[str],
                   long: bool = False) -> list[dict[str, Any]]:
    # Date is per day (not per minute) so the prefix stays cacheable all day.
    style = STYLE_LONG if long else STYLE_SHORT
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": f"{SYSTEM_PROMPT} {style} Hoje: {data_extenso()}."},
    ]
    for item in history[-config.LLM_HISTORY_MESSAGES:]:
        if item.get("role") in ("user", "assistant") and item.get("content"):
            messages.append({"role": item["role"], "content": str(item["content"])[:400]})
    if context:
        messages.append({"role": "system", "content": "\n".join(context)})
    messages.append({"role": "user", "content": text})
    return messages


def register_builtin() -> None:
    registry.register(META_TOOL)
