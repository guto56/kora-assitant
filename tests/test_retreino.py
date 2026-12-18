"""Retreino de verdade (wakeword/aprender.py) com trechos montados a partir das falas de referência.

Confere, numa pasta temporária:
  1. com poucos trechos, não treina e não troca nada
  2. com trechos suficientes, treina, testa nos trechos separados e troca o modelo; o servidor
     passa a servir o aprendido; as falas de referência continuam acordando a Kora
  3. um modelo estragado (que dispara sempre) nunca seria trocado: a comparação barra

Precisa só de numpy (pip install -r wakeword/requirements-aprender.txt).
Leva uns 20 segundos.

Rodar:  python tests/test_retreino.py
"""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "wakeword"))

try:
    import numpy as np
except ImportError as e:
    print(f"pulado: falta {e.name} (pip install -r wakeword/requirements-aprender.txt)")
    sys.exit(0)

import aprender as A  # noqa: E402  (o script de treino)

fail = 0


def ok(cond: bool, msg: str) -> None:
    global fail
    fail += not cond
    print("ok  " if cond else "FAIL", msg)


def wav_bytes(x) -> bytes:
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes())
    return b.getvalue()


def montar(dest: Path, n: int, seed: int = 0) -> None:
    """n acertos ("Kora…" com volume, atraso e chiado diferentes) e n falsos disparos
    (ruído e a parte da fala depois do "Kora"), no mesmo formato que o servidor guarda."""
    rng = np.random.default_rng(seed)
    feats = A.Features()
    so, fala = A.ler_wav(A.FIXTURES[0]), A.ler_wav(A.FIXTURES[1])
    pasta = dest / "uso" / "2026-12-18"
    pasta.mkdir(parents=True, exist_ok=True)
    k = 0

    def put(x, rotulo, disparo):
        nonlocal k
        ident = f"t{seed}-{k:03d}"
        k += 1
        (pasta / f"{ident}.wav").write_bytes(wav_bytes(x))
        (pasta / f"{ident}.json").write_text(json.dumps({"id": ident, "tipo": "disparo", "rotulo": rotulo, "disparo_s": disparo}))

    for i in range(n):
        src = so if i % 2 == 0 else fala
        x = np.concatenate([np.zeros(int(rng.uniform(0, 0.4) * 16000), np.float32), src * rng.uniform(0.4, 1.5)])
        x = x + rng.standard_normal(len(x)).astype(np.float32) * 0.003
        J, t = A.janelas(feats, x)
        s = A.pontuar(A.BASE, J)
        hit = np.nonzero(s >= 0.5)[0]
        put(x, "kora", float(t[hit[0]]) if len(hit) else None)
    for i in range(n):
        ruido = rng.standard_normal(int(rng.uniform(1.5, 3) * 16000)).astype(np.float32) * rng.uniform(0.002, 0.05)
        x = np.concatenate([ruido, fala[32000:] * rng.uniform(0.4, 1.5)]) if i % 2 else ruido
        put(x, "nao", float(rng.uniform(0.5, 1.2)))


def treinar(dados: Path) -> dict:
    env = dict(os.environ, KORA_DADOS_APRENDER=str(dados))
    r = subprocess.run([sys.executable, str(ROOT / "wakeword" / "aprender.py"), "treinar"], env=env,
                       capture_output=True, text=True, cwd=ROOT, timeout=600)
    print(r.stdout[-1500:], r.stderr[-1500:], sep="")
    ok(r.returncode == 0, "o treino terminou sem erro")
    return json.loads((dados / "modelo" / "estado.json").read_text())


with tempfile.TemporaryDirectory() as tmp:
    dados = Path(tmp)

    # 1. poucos trechos
    montar(dados, 2, seed=1)
    est = treinar(dados)
    ok(not est["historico"][-1]["trocou"] and "poucos" in est["historico"][-1]["resultado"], "com poucos trechos não troca")
    ok(not (dados / "modelo" / "kora.onnx").exists(), "nenhum modelo aprendido ainda")

    # 2. trechos suficientes
    montar(dados, 24, seed=2)
    est = treinar(dados)
    ultimo = est["historico"][-1]
    ok(ultimo["trocou"], f"trocou o modelo: {ultimo['resultado']}")
    ok(ultimo["novo"]["acerto"] >= ultimo["atual"]["acerto"] and ultimo["novo"]["falsos"] <= ultimo["atual"]["falsos"],
       "o novo é pelo menos tão bom quanto o atual nos trechos de teste")
    aprendido = dados / "modelo" / "kora.onnx"
    ok(aprendido.exists() and not (dados / "modelo" / "candidato.onnx").exists(), "modelo aprendido no lugar, sem sobras")
    feats = A.Features()
    for f in A.FIXTURES:
        s = float(A.pontuar(aprendido, A.janelas(feats, A.ler_wav(f))[0]).max())
        ok(s >= A.LIMIAR, f"o aprendido ainda acorda com {f.name} ({s:.2f})")
    # mesmo formato de entrada e saída que a caixinha usa
    from onnx_numpy import Modelo
    mo = Modelo(aprendido)
    ok(mo.entradas == ["input"] and mo.saidas == ["score"], "entrada/saída iguais às do original")
    try:
        import onnxruntime as ort   # se tiver, confere que o onnxruntime abre e dá a mesma nota
        sess = ort.InferenceSession(str(aprendido), providers=["CPUExecutionProvider"])
        J = A.janelas(feats, A.ler_wav(A.FIXTURES[0]))[0]
        d = float(np.abs(sess.run(None, {"input": J})[0][:, 0] - A.pontuar(aprendido, J)).max())
        ok(d < 1e-4, f"onnxruntime abre o modelo gravado e dá a mesma nota (diferença {d:.1e})")
    except ImportError:
        print("(sem onnxruntime aqui: pulei a conferência com ele)")
    ncache = len(list((dados / "uso").glob("*/*.emb*.npz")))
    ok(ncache > 0, f"embeddings guardados ao lado dos trechos ({ncache} arquivos)")

    # o servidor passa a servir o aprendido
    env = dict(os.environ, KORA_DADOS_APRENDER=str(dados))
    out = subprocess.run([sys.executable, "-c", "from kora import aprender as a; print(a.modelo_servido() == a.MODELO_APRENDIDO)"],
                         env=env, capture_output=True, text=True, cwd=ROOT)
    ok(out.stdout.strip() == "True", "o servidor serve o modelo aprendido")

    # 3. um modelo estragado (dispara sempre) é barrado pela comparação
    os.environ["KORA_DADOS_APRENDER"] = str(dados)
    c = A.caminhos()
    teste = [m for m in A.carregar(c) if A.no_teste(m["id"]) and m["rotulo"] != "provavel"]
    te = A.montar(feats, teste, np.random.default_rng(0), aumentar=False)
    net = A.Cabeca.de_onnx(A.BASE, te[0])
    net.p["W3"][:] = 0
    net.p["b3"][:] = 10.0                      # nota ~1 para tudo
    ruim = dados / "ruim.onnx"
    net.exportar(ruim)
    fx = {f.name: A.janelas(feats, A.ler_wav(f))[0] for f in A.FIXTURES}
    m_atual, m_ruim = A.medir(aprendido, te, feats, fx), A.medir(ruim, te, feats, fx)
    trocar, motivo = A.decidir(m_atual, m_ruim)
    ok(not trocar, f"modelo que dispara sempre não é trocado ({motivo})")
    net.p["b3"][:] = -10.0                     # nota ~0 para tudo
    net.exportar(ruim)
    trocar, motivo = A.decidir(m_atual, A.medir(ruim, te, feats, fx))
    ok(not trocar, f"modelo que nunca acorda não é trocado ({motivo})")

print("FALHOU" if fail else "todos passaram")
sys.exit(1 if fail else 0)
