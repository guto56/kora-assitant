"""Segunda checagem do nome no servidor (kora.text.wake_at_start).

Rodar:  python tests/test_wake_check.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from kora.text import wake_at_start  # noqa: E402

SIM = ["Kora, que horas são?", "Cora acende a luz", "ei Kora toca música", "Ok, Kora.", "Quora qual a previsão",
       "Korra liga a TV", "Kora"]
NAO = ["a hora que a gente chegar", "cara, que dia", "agora não", "toca música", "Laura, vem cá",
       "eu falei com a Kora ontem", ""]

fail = 0
for t in SIM:
    ok = wake_at_start(t)
    fail += not ok
    print("ok  " if ok else "FAIL", "começa com Kora:", repr(t))
for t in NAO:
    ok = not wake_at_start(t)
    fail += not ok
    print("ok  " if ok else "FAIL", "não começa com Kora:", repr(t))
sys.exit(1 if fail else 0)
