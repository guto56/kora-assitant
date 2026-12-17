"""Central configuration, read once from .env."""
import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _env(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


OPENROUTER_API_KEY = _env("OPENROUTER_API_KEY")
# Fast non-reasoning model first; fallbacks are tried by OpenRouter if the first fails.
OPENROUTER_MODEL = _env("OPENROUTER_MODEL", "google/gemma-4-26b-a4b-it")
OPENROUTER_FALLBACKS = [m.strip() for m in _env("OPENROUTER_FALLBACKS", "deepseek/deepseek-v4.1-flash").split(",") if m.strip()]
# "off" disables hidden reasoning tokens (the main latency cost of deepseek-v4.1-flash).
OPENROUTER_REASONING = _env("OPENROUTER_REASONING", "off").lower()
LLM_MAX_TOKENS = int(_env("KORA_MAX_TOKENS", "180"))
LLM_HISTORY_MESSAGES = int(_env("KORA_HISTORY", "6"))

KORA_VOICE = _env("KORA_VOICE", "pt-BR-FranciscaNeural")
KORA_TTS_RATE = _env("KORA_TTS_RATE", "+12%")
KORA_TZ = _env("KORA_TZ", "America/Cuiaba")

HA_URL = _env("HA_URL").rstrip("/")
HA_TOKEN = _env("HA_TOKEN")
HA_REFRESH_SECONDS = int(_env("HA_REFRESH_SECONDS", "300"))

WEBHOOK_N8N_URL = _env("WEBHOOK_N8N_URL")

# Declarative tools (webhooks/automations) and MCP servers. Both optional.
TOOLS_FILE = BASE_DIR / _env("KORA_TOOLS_FILE", "tools.json")
MCP_FILE = BASE_DIR / _env("KORA_MCP_FILE", "mcp_servers.json")
MAX_TOOLS_PER_CALL = int(_env("KORA_MAX_TOOLS", "6"))
