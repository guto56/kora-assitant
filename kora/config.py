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
LLM_MAX_TOKENS = int(_env("KORA_MAX_TOKENS", "180"))  # resposta curta (padrão)
LLM_MAX_TOKENS_LONG = int(_env("KORA_MAX_TOKENS_LONG", "900"))  # quando pede explicação ou receita
LLM_HISTORY_MESSAGES = int(_env("KORA_HISTORY", "6"))

# Voz grátis de reserva (edge-tts), usada quando não há chave de ElevenLabs/Cartesia.
KORA_VOICE = _env("KORA_VOICE", "pt-BR-FranciscaNeural")
KORA_TTS_RATE = _env("KORA_TTS_RATE", "+12%")

# Voz na nuvem: "auto" escolhe ElevenLabs se houver chave, senão Cartesia, senão edge-tts.
TTS_PROVIDER = _env("KORA_TTS_PROVIDER", "auto").lower()
# Transcrição da fala gravada pela caixinha: "auto" usa o mesmo provedor da voz
# (ElevenLabs Scribe ou Cartesia ink-whisper); "navegador" usa o texto do Chrome.
STT_PROVIDER = _env("KORA_STT_PROVIDER", "auto").lower()
TTS_CONCURRENCY = int(_env("KORA_TTS_CONCURRENCY", "2"))  # frases sintetizadas ao mesmo tempo
TTS_SAMPLE_RATE = int(_env("KORA_TTS_SAMPLE_RATE", "24000"))  # PCM que a caixinha toca

ELEVENLABS_API_KEY = _env("ELEVENLABS_API_KEY")
ELEVENLABS_VOICE_ID = _env("ELEVENLABS_VOICE_ID", "XrExE9yKIg1WjnnlVkGX")  # Matilda (voz padrão da ElevenLabs)
ELEVENLABS_MODEL = _env("ELEVENLABS_MODEL", "eleven_v4_turbo")
ELEVENLABS_STT_MODEL = _env("ELEVENLABS_STT_MODEL", "scribe_v3")
ELEVENLABS_SPEED = float(_env("ELEVENLABS_SPEED", "1.05"))

CARTESIA_API_KEY = _env("CARTESIA_API_KEY")
CARTESIA_VOICE_ID = _env("CARTESIA_VOICE_ID", "700d1ee3-a641-4018-ba6e-899dcadc9e2b")  # "Pleasant Brazilian Lady"
CARTESIA_MODEL = _env("CARTESIA_MODEL", "sonic-3.6")
CARTESIA_VERSION = _env("CARTESIA_VERSION", "2026-08-14")
CARTESIA_SPEED = float(_env("CARTESIA_SPEED", "1.05"))


def _pick_tts() -> str:
    if TTS_PROVIDER in {"elevenlabs", "cartesia", "edge"}:
        return TTS_PROVIDER
    if ELEVENLABS_API_KEY:
        return "elevenlabs"
    if CARTESIA_API_KEY:
        return "cartesia"
    return "edge"


def _pick_stt() -> str:
    if STT_PROVIDER in {"elevenlabs", "cartesia", "navegador"}:
        return STT_PROVIDER
    if _pick_tts() == "cartesia" and CARTESIA_API_KEY:
        return "cartesia"
    if ELEVENLABS_API_KEY:
        return "elevenlabs"
    if CARTESIA_API_KEY:
        return "cartesia"
    return "navegador"


TTS = _pick_tts()
STT = _pick_stt()
KORA_TZ = _env("KORA_TZ", "America/Cuiaba")
# Wake word: acima de limiar + margem a nuvem confia no modelo; perto do limiar confere "Kora" no texto
WAKE_MARGEM = float(_env("KORA_WAKE_MARGEM", "0.05"))
WAKE_LIMIAR_PADRAO = 0.7   # limiar da sensibilidade média, quando a caixinha não manda o dela

# Pesquisa na web pelo próprio OpenRouter (plugin "web"): usa a mesma OPENROUTER_API_KEY.
# exa (padrão): US$0,007 por pesquisa, modo fast (~450 ms); instant (~250 ms) é mais rápido e raso.
# parallel: US$0,005 no modo basic (~1 s); o turbo, de US$0,001, só funciona em inglês e japonês.
WEB_SEARCH = _env("KORA_WEB_SEARCH", "on").lower() not in ("off", "0", "false", "nao", "não")
WEB_ENGINE = _env("KORA_WEB_ENGINE", "exa")
WEB_MODE = _env("KORA_WEB_MODE", "")  # vazio = exa: fast, parallel: basic
WEB_RESULTS = int(_env("KORA_WEB_RESULTS", "3"))

HA_URL = _env("HA_URL").rstrip("/")
HA_TOKEN = _env("HA_TOKEN")
HA_REFRESH_SECONDS = int(_env("HA_REFRESH_SECONDS", "300"))

WEBHOOK_N8N_URL = _env("WEBHOOK_N8N_URL")

# Declarative tools (webhooks/automations) and MCP servers. Both optional.
TOOLS_FILE = BASE_DIR / _env("KORA_TOOLS_FILE", "tools.json")
MCP_FILE = BASE_DIR / _env("KORA_MCP_FILE", "mcp_servers.json")
MAX_TOOLS_PER_CALL = int(_env("KORA_MAX_TOOLS", "6"))

# Aprender com o uso (kora/aprender.py): guarda os disparos reais da wake word e retreina sozinha.
APRENDER = _env("KORA_APRENDER", "on").lower() not in ("off", "0", "false", "nao", "não")
APRENDER_DIAS = int(_env("KORA_APRENDER_DIAS", "30"))  # depois disso os trechos são apagados
APRENDER_HORA = int(_env("KORA_APRENDER_HORA", "3"))   # retreino a partir desta hora (fuso KORA_TZ)


def tz():
    from zoneinfo import ZoneInfo
    return ZoneInfo(KORA_TZ)
