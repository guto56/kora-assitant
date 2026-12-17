import base64
import io
import json
import os
import re
from datetime import datetime
from typing import Any, Dict, List
from zoneinfo import ZoneInfo

import edge_tts
import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

load_dotenv()

OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY", "").strip()
OPENROUTER_MODEL = os.getenv("OPENROUTER_MODEL", "deepseek/deepseek-v4.1-flash").strip()
KORA_VOICE = os.getenv("KORA_VOICE", "pt-BR-FranciscaNeural").strip()
KORA_TZ = os.getenv("KORA_TZ", "America/Cuiaba").strip()
HA_URL = os.getenv("HA_URL", "").strip().rstrip("/")
HA_TOKEN = os.getenv("HA_TOKEN", "").strip()
WEBHOOK_N8N_URL = os.getenv("WEBHOOK_N8N_URL", "").strip()

app = FastAPI(title="Kora Backend")
app.mount("/static", StaticFiles(directory="static"), name="static")

DIAS_PT = {
    "Monday": "segunda-feira",
    "Tuesday": "terça-feira",
    "Wednesday": "quarta-feira",
    "Thursday": "quinta-feira",
    "Friday": "sexta-feira",
    "Saturday": "sábado",
    "Sunday": "domingo",
}


class CommandRequest(BaseModel):
    text: str
    history: List[Dict[str, str]] = []


def agora_dt() -> datetime:
    return datetime.now(ZoneInfo(KORA_TZ))


def agora_pt() -> str:
    now = agora_dt()
    dia = DIAS_PT.get(now.strftime("%A"), now.strftime("%A"))
    return f"{dia}, {now.strftime('%d/%m/%Y às %H:%M')}"


def resposta_rapida_local(texto: str) -> str | None:
    t = re.sub(r"[^\w\sáàâãéêíóôõúç]", "", texto.lower()).strip()
    if t in ("que horas são", "que horas sao", "horas", "hora"):
        now = agora_dt()
        return f"Agora são {now.strftime('%H:%M')}."
    if t in ("que dia é hoje", "que dia e hoje", "data de hoje", "hoje é que dia", "hoje e que dia"):
        return f"Hoje é {agora_pt()}."
    return None


TOOL_CLOCK = {
    "type": "function",
    "function": {
        "name": "obter_data_hora",
        "description": "Retorna data e hora atuais.",
        "parameters": {"type": "object", "properties": {}},
    },
}

TOOL_HA_CONTROL = {
    "type": "function",
    "function": {
        "name": "controlar_home_assistant",
        "description": "Executa serviço no Home Assistant (turn_on, turn_off, toggle).",
        "parameters": {
            "type": "object",
            "properties": {
                "domain": {"type": "string"},
                "service": {"type": "string"},
                "entity_id": {"type": "string"},
            },
            "required": ["domain", "service", "entity_id"],
        },
    },
}

TOOL_HA_STATE = {
    "type": "function",
    "function": {
        "name": "consultar_estado_ha",
        "description": "Consulta estado de entidade no Home Assistant.",
        "parameters": {
            "type": "object",
            "properties": {"entity_id": {"type": "string"}},
            "required": ["entity_id"],
        },
    },
}

TOOL_WEBHOOK = {
    "type": "function",
    "function": {
        "name": "disparar_webhook",
        "description": "Envia ação para webhook/n8n.",
        "parameters": {
            "type": "object",
            "properties": {
                "acao": {"type": "string"},
                "payload": {"type": "object", "additionalProperties": True},
            },
            "required": ["acao"],
        },
    },
}


def motor_primario_selecionar_tools(texto: str) -> List[Dict[str, Any]]:
    t = texto.lower()
    selected: List[Dict[str, Any]] = []

    if re.search(r"\b(hora|horas|que horas|data|hoje|dia da semana|calendário)\b", t):
        selected.append(TOOL_CLOCK)

    if re.search(r"\b(luz|luzes|acende|apaga|liga|desliga|tomada|ar|temperatura|sensor|casa|quarto|sala)\b", t):
        selected.append(TOOL_HA_CONTROL)
        selected.append(TOOL_HA_STATE)

    if re.search(r"\b(automação|automacao|webhook|n8n|avisa|envia|dispara)\b", t):
        selected.append(TOOL_WEBHOOK)

    return selected


async def executar_tool(name: str, args: Dict[str, Any]) -> str:
    if name == "obter_data_hora":
        return f"Agora: {agora_pt()}."

    if name == "controlar_home_assistant":
        if not HA_URL or not HA_TOKEN:
            return "HA não configurado."
        url = f"{HA_URL}/api/services/{args['domain']}/{args['service']}"
        headers = {"Authorization": f"Bearer {HA_TOKEN}", "Content-Type": "application/json"}
        async with httpx.AsyncClient(timeout=6.0) as client:
            resp = await client.post(url, headers=headers, json={"entity_id": args["entity_id"]})
            return f"HA {resp.status_code}"

    if name == "consultar_estado_ha":
        if not HA_URL or not HA_TOKEN:
            return "HA não configurado."
        url = f"{HA_URL}/api/states/{args['entity_id']}"
        headers = {"Authorization": f"Bearer {HA_TOKEN}"}
        async with httpx.AsyncClient(timeout=6.0) as client:
            resp = await client.get(url, headers=headers)
            if resp.status_code >= 400:
                return f"HA erro {resp.status_code}"
            return f"Estado: {resp.json().get('state')}"

    if name == "disparar_webhook":
        if not WEBHOOK_N8N_URL:
            return "Webhook não configurado."
        async with httpx.AsyncClient(timeout=6.0) as client:
            resp = await client.post(
                WEBHOOK_N8N_URL,
                json={"acao": args.get("acao"), "payload": args.get("payload", {})},
            )
            return f"Webhook {resp.status_code}"

    return "Tool desconhecida."


async def sintetizar_voz_base64(texto: str) -> str | None:
    try:
        comm = edge_tts.Communicate(texto, KORA_VOICE, rate="+12%")
        buf = io.BytesIO()
        async for chunk in comm.stream():
            if chunk["type"] == "audio":
                buf.write(chunk["data"])
        return base64.b64encode(buf.getvalue()).decode("ascii") if buf.tell() > 0 else None
    except Exception:
        return None


@app.get("/")
async def index():
    return FileResponse("static/index.html")


@app.get("/favicon.ico")
async def favicon():
    return Response(status_code=204)


@app.post("/api/kora")
async def kora_command(req: CommandRequest):
    fast = resposta_rapida_local(req.text)
    if fast:
        return {"reply": fast, "audio_base64": await sintetizar_voz_base64(fast)}

    if not OPENROUTER_API_KEY:
        raise HTTPException(status_code=400, detail="OPENROUTER_API_KEY ausente no .env")

    tools = motor_primario_selecionar_tools(req.text)

    sys_content = (
        f"Você é Kora. Responda curto e direto em pt-BR, sem markdown. "
        f"Hora local ({KORA_TZ}): {agora_pt()}."
    )

    messages: List[Dict[str, Any]] = [{"role": "system", "content": sys_content}]
    for item in req.history[-4:]:
        if item.get("role") in ("user", "assistant") and item.get("content"):
            messages.append({"role": item["role"], "content": item["content"]})
    messages.append({"role": "user", "content": req.text})

    headers = {"Authorization": f"Bearer {OPENROUTER_API_KEY}", "Content-Type": "application/json"}

    async with httpx.AsyncClient(timeout=15.0) as client:
        for _ in range(3):
            body: Dict[str, Any] = {
                "model": OPENROUTER_MODEL,
                "messages": messages,
                "provider": {"sort": "latency"},
                "max_tokens": 110,
            }
            if tools:
                body["tools"] = tools
                body["tool_choice"] = "auto"

            resp = await client.post(
                "https://openrouter.ai/api/v1/chat/completions",
                headers=headers,
                json=body,
            )
            if resp.status_code >= 400:
                raise HTTPException(status_code=resp.status_code, detail=resp.text)

            msg = resp.json()["choices"][0]["message"]
            tool_calls = msg.get("tool_calls") or []
            if not tool_calls:
                reply = (msg.get("content") or "Pronto.").strip()
                return {"reply": reply, "audio_base64": await sintetizar_voz_base64(reply)}

            messages.append(msg)
            for tc in tool_calls:
                fn = tc["function"]["name"]
                try:
                    args = json.loads(tc["function"].get("arguments") or "{}")
                except json.JSONDecodeError:
                    args = {}
                res_txt = await executar_tool(fn, args)
                messages.append({"role": "tool", "tool_call_id": tc["id"], "content": res_txt})

    return {"reply": "Feito.", "audio_base64": await sintetizar_voz_base64("Feito.")}
