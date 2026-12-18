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
          "Agora? Que horas são?": "Que horas são?", "Corra, liga a luz": "liga a luz",
          "Coral, timer de 10 segundos.": "timer de 10 segundos", "Kora, que horas são?": "que horas são?"}
for t, cmd in DEPOIS.items():
    ok = wake_at_start(t, after_trigger=True) and strip_wake(t) == cmd
    fail += not ok
    print("ok  " if ok else "FAIL", "depois do disparo vale:", repr(t), "->", repr(strip_wake(t)))
# fala normal continua barrada, mesmo depois do disparo (sem pausa depois de agora/cara/hora)
for t in ["o coral cantou", "agora não", "a hora que a gente chegar", "agora vou dormir", "cara que legal", "toca música",
          "Laura, vem cá", "eu falei com a Kora ontem", ""]:
    ok = not wake_at_start(t, after_trigger=True)
    fail += not ok
    print("ok  " if ok else "FAIL", "depois do disparo continua barrado:", repr(t))

# Confiar no modelo: com folga acima do limiar a nuvem não confere o texto (log de 18/12, 22:24)
import os  # noqa: E402
os.environ.setdefault("KORA_STT", "navegador")
import server  # noqa: E402

CASOS = [((0.84, 0.7), True), ((0.74, 0.7), True), ((0.73, 0.7), True), ((0.72, 0.7), False), ((0.70, 0.7), False),
         ((0.92, 0.9), False), ((0.93, 0.9), True), ((0.80, None), True), ((0.72, None), False), ((None, 0.7), False)]
for (nota, limiar), quer in CASOS:
    ok = server.modelo_confiante(nota, limiar) == quer
    fail += not ok
    print("ok  " if ok else "FAIL", f"nota {nota} com limiar {limiar}:", "confia" if quer else "confere o texto")
sys.exit(1 if fail else 0)
