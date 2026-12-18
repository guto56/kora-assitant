"""Segunda checagem do nome no servidor (kora.text.wake_at_start).

Rodar:  python tests/test_wake_check.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from kora.text import strip_wake, wake_at_start  # noqa: E402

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

# Logo depois do modelo disparar (wake_check): como a nuvem escreveu o "Kora" de verdade no teste
DEPOIS = {"Agora. Que dia é hoje?": "Que dia é hoje?", "Cara, que dia é hoje?": "que dia é hoje?",
          "Agora? Que horas são?": "Que horas são?", "Corra, liga a luz": "liga a luz", "Kora, que horas são?": "que horas são?"}
for t, cmd in DEPOIS.items():
    ok = wake_at_start(t, after_trigger=True) and strip_wake(t) == cmd
    fail += not ok
    print("ok  " if ok else "FAIL", "depois do disparo vale:", repr(t), "->", repr(strip_wake(t)))
# fala normal continua barrada, mesmo depois do disparo (sem pausa depois de agora/cara/hora)
for t in ["agora não", "a hora que a gente chegar", "agora vou dormir", "cara que legal", "toca música",
          "Laura, vem cá", "eu falei com a Kora ontem", ""]:
    ok = not wake_at_start(t, after_trigger=True)
    fail += not ok
    print("ok  " if ok else "FAIL", "depois do disparo continua barrado:", repr(t))
sys.exit(1 if fail else 0)
