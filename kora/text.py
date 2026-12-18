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


WAKE_WORDS = {"kora", "cora", "korah", "korra", "quora", "corra", "corre", "core", "cura", "kura", "koora"}


def _edit(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _is_wake(word: str, comma: bool) -> bool:
    w = norm(word)
    if w in WAKE_WORDS:
        return True
    # A transcrição às vezes troca "Kora," por "Agora,", "Cara," ou "Hora,": só com vírgula
    # logo depois (é como a pessoa chama) e só a primeira palavra.
    return comma and 3 <= len(w) <= 6 and min(_edit(w, "kora"), _edit(w, "cora")) <= 2


def _paused(word: str) -> bool:
    """A transcrição pôs pausa depois da palavra ("Agora?", "Cara,", "Kora."): é como a pessoa chama."""
    return bool(re.search(r"[,.!?:;…]$", word))


def strip_wake(text: str) -> str:
    """Removes the wake word typed or spoken at the start or end ("Kora, acende a luz",
    "Corre, que horas são?")."""
    words = text.strip().split()
    while len(words) > 1 and _is_wake(words[0], _paused(words[0])):
        words.pop(0)
    if len(words) == 1 and norm(words[0]) in WAKE_WORDS:
        words.pop(0)
    while words and norm(words[-1]) in WAKE_WORDS:
        words.pop()
    return " ".join(words).strip(" ,.:;-")


# ---- segunda checagem do nome (igual ao static/wake.js, em Python)
_WAKE_TARGET = "kora"
_WAKE_MISHEARINGS = {"gora", "kola", "karol", "coura", "koura", "kore", "core", "korah", "cora"}
_WAKE_COMMON = {"cara", "hora", "horas", "ora", "agora", "cola", "nora", "coro", "cura", "cor", "corda",
                "gorda", "bora", "fora", "mora", "dora", "aurora", "coral", "corpo", "conta"}
# Como a transcrição costuma escrever "Kora" dito de verdade (o log do teste: "Agora? Que horas são?",
# "Cara, que dia é hoje?"). Só valem logo depois de o modelo disparar, como primeira palavra.
_WAKE_SOUNDALIKE_RARE = {"cora", "corra", "korra", "gora", "kola", "coura", "koura", "quora", "kora"}
_WAKE_SOUNDALIKE_COMMON = {"agora", "cara", "hora", "ora", "cola", "coral"}   # palavras comuns: exigem pausa depois
_WAKE_FILLERS = {"ei", "ey", "hey", "oi", "ok", "okay", "e", "ah", "o", "alo", "ola", "psiu", "opa"}


def _phonetic(word: str) -> str:
    s = re.sub(r"[^a-z]", "", norm(word))
    s = re.sub(r"^h", "", s)
    s = re.sub(r"qu(?=[aeiou])", "k", s).replace("q", "k")
    s = re.sub(r"c(?=[aou])", "k", s).replace("ch", "x").replace("rr", "r")
    s = re.sub(r"([a-z])\1+", r"\1", s)
    s = re.sub(r"h$", "", s).replace("ou", "o")
    return s


def _edit_distance(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def wake_word_score(word: str) -> float:
    """0..1: quanto uma palavra soa como "Kora"."""
    n = norm(word)
    if not n:
        return 0.0
    if n in _WAKE_COMMON:
        return 0.35
    p = _phonetic(n)
    if p == _WAKE_TARGET:
        return 1.0
    if n in _WAKE_MISHEARINGS:
        return 0.85
    d = _edit_distance(p, _WAKE_TARGET)
    if d == 1 and len(p) >= 3:
        return 0.7
    if d == 2 and len(p) >= 4:
        return 0.4
    return 0.0


def wake_at_start(text: str, threshold: float = 0.7, after_trigger: bool = False) -> bool:
    """True quando a transcrição começa com "Kora" (pode ter "ei", "ok"… antes).

    after_trigger: o modelo da wake word acabou de disparar. Aí a primeira palavra também vale se for
    um jeito comum de a transcrição escrever "Kora": cora, corra… sempre; agora, cara, hora só com
    pausa logo depois ("Agora? Que horas são?"), porque "agora não" ou "a hora que" são fala normal."""
    for w in text.strip().split()[:3]:
        if wake_word_score(w) >= threshold:
            return True
        n = norm(w)
        if after_trigger and (n in _WAKE_SOUNDALIKE_RARE or (n in _WAKE_SOUNDALIKE_COMMON and _paused(w))):
            return True
        if n not in _WAKE_FILLERS:
            return False
    return False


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


# Palavras que não devem ficar no fim de um pedaço cortado (soaria truncado).
_DANGLING = {
    "a", "o", "as", "os", "um", "uma", "uns", "umas", "de", "da", "do", "das", "dos", "em", "na", "no",
    "nas", "nos", "e", "ou", "que", "com", "por", "pra", "para", "pelo", "pela", "se", "mas", "seu", "sua",
    "meu", "minha", "te", "lhe", "ao", "à", "às", "aos", "não", "mais", "muito", "bem",
}


class SentenceSplitter:
    """Cuts a token stream into speakable chunks as early as possible.

    The first chunk is what the person waits for, so it is cut early: at the
    first comma after a few characters, or, if no punctuation comes, at a
    word boundary once there are enough words (never right after "de", "a",
    "que"...). The voice gets the earlier text as previous_text, so the pieces
    still sound like one sentence. Later chunks prefer whole sentences.
    """

    def __init__(self, first_soft_min: int = 12, soft_min: int = 90, first_words: int = 6):
        self.buf = ""
        self.count = 0
        self.first_soft_min = first_soft_min
        self.soft_min = soft_min
        self.first_words = first_words

    def _first_word_cut(self) -> int | None:
        """Where to cut the first chunk when no punctuation came yet."""
        parts = list(re.finditer(r"\S+", self.buf))
        # the last word may still be growing: only count words followed by a space
        done = [m for m in parts if m.end() < len(self.buf)]
        if len(done) < self.first_words or len(self.buf.strip()) < 24:
            return None
        for k in range(len(done) - 1, 2, -1):  # volta até a 4ª palavra, nunca menos
            if norm(done[k].group()) not in _DANGLING:
                return done[k].end()
        return None

    def feed(self, delta: str) -> list[str]:
        self.buf += delta
        out: list[str] = []
        while True:
            m = _SENTENCE_END.search(self.buf)
            if m and m.group(2):  # punctuation followed by whitespace: a full sentence
                cut = m.end()
            else:
                limit = self.first_soft_min if self.count == 0 else self.soft_min
                cut = None
                for sm in _SOFT_END.finditer(self.buf):
                    if sm.start() >= limit:
                        cut = sm.end()
                        break
                if cut is None and self.count == 0:
                    cut = self._first_word_cut()
                if cut is None:
                    break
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
