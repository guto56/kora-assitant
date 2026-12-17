"""Text helpers shared by the router and integrations."""
import re
import unicodedata
from datetime import datetime
from zoneinfo import ZoneInfo

from . import config

STOPWORDS = {
    "a", "o", "as", "os", "da", "do", "das", "dos", "de", "na", "no", "nas", "nos",
    "em", "um", "uma", "pra", "para", "por", "favor", "pf", "ai", "aí", "e", "me",
    "kora", "ta", "tá", "ja", "já", "agora",
}

DIAS_PT = ["segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo"]
MESES_PT = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho",
            "agosto", "setembro", "outubro", "novembro", "dezembro"]


def norm(text: str) -> str:
    """Lowercase, no accents, no punctuation, single spaces."""
    t = unicodedata.normalize("NFKD", text.lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = re.sub(r"[^\w\s%]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


WAKE_WORDS = {"kora", "cora", "korah", "korra", "quora"}


def strip_wake(text: str) -> str:
    """Removes the wake word typed or spoken at the start or end ("Kora, acende a luz")."""
    words = text.strip().split()
    while words and norm(words[0]) in WAKE_WORDS:
        words.pop(0)
    while words and norm(words[-1]) in WAKE_WORDS:
        words.pop()
    return " ".join(words).strip(" ,.:;-")


def tokens(text: str) -> list[str]:
    return [w for w in norm(text).split() if w not in STOPWORDS]


def now() -> datetime:
    return datetime.now(ZoneInfo(config.KORA_TZ))


def data_extenso(dt: datetime | None = None) -> str:
    dt = dt or now()
    return f"{DIAS_PT[dt.weekday()]}, {dt.day} de {MESES_PT[dt.month - 1]} de {dt.year}"


def hora_falada(dt: datetime | None = None) -> str:
    dt = dt or now()
    return f"{dt.hour}:{dt.minute:02d}"


_SENTENCE_END = re.compile(r"([.!?…]+)(\s+|$)")
_SOFT_END = re.compile(r"([,;:])\s+")


class SentenceSplitter:
    """Cuts a token stream into speakable chunks as early as possible.

    The first chunk may be cut at a comma once it is long enough, so speech
    starts sooner; later chunks prefer whole sentences.
    """

    def __init__(self, first_soft_min: int = 28, soft_min: int = 90):
        self.buf = ""
        self.count = 0
        self.first_soft_min = first_soft_min
        self.soft_min = soft_min

    def feed(self, delta: str) -> list[str]:
        self.buf += delta
        out: list[str] = []
        while True:
            m = _SENTENCE_END.search(self.buf)
            if m and m.group(2):  # punctuation followed by whitespace: a full sentence
                cut = m.end()
            else:
                limit = self.first_soft_min if self.count == 0 else self.soft_min
                soft = None
                for sm in _SOFT_END.finditer(self.buf):
                    if sm.start() >= limit:
                        soft = sm
                        break
                if not soft:
                    break
                cut = soft.end()
            piece = self.buf[:cut].strip()
            self.buf = self.buf[cut:]
            if piece:
                out.append(piece)
                self.count += 1
        return out

    def flush(self) -> list[str]:
        piece = self.buf.strip()
        self.buf = ""
        return [piece] if piece else []


def clean_for_speech(text: str) -> str:
    """Strip markdown the model may still emit."""
    t = re.sub(r"[*_`#>]+", "", text)
    t = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", t)
    return re.sub(r"\s+", " ", t).strip()
