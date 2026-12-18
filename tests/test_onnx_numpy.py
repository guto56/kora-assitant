"""O leitor de .onnx em numpy (wakeword/onnx_numpy.py), que deixa o retreino rodar sem onnxruntime.

Confere:
  1. as falas de referência dão as mesmas notas de sempre (medidas com o onnxruntime no treino)
  2. gravar a cabeça e ler de volta dá os mesmos números e a mesma nota
  3. se o onnxruntime estiver instalado, as três redes dão o mesmo resultado nos dois

Precisa só de numpy.  Rodar:  python tests/test_onnx_numpy.py
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "wakeword"))

try:
    import numpy as np
except ImportError:
    print("pulado: falta numpy")
    sys.exit(0)

import aprender as A  # noqa: E402
import onnx_numpy as on  # noqa: E402

fail = 0


def ok(c, msg):
    global fail
    print(("ok   " if c else "FAIL ") + msg)
    fail += 0 if c else 1


# 1. notas das falas de referência (valores do onnxruntime: wakeword/README.md e kora.avaliacao.json)
feats = A.Features()
esperado = {"so-kora.wav": 0.926, "fala-kora.wav": 0.942}
for f in A.FIXTURES:
    s = float(A.pontuar(A.BASE, A.janelas(feats, A.ler_wav(f))[0]).max())
    ok(abs(s - esperado[f.name]) < 0.005, f"{f.name}: nota {s:.3f} (esperado {esperado[f.name]})")

# 2. gravar e ler de volta
base = on.Modelo(A.BASE).iniciais
rng = np.random.default_rng(3)
p = {k: (v + rng.normal(0, 0.01, v.shape)).astype(np.float32) for k, v in base.items() if k in ("W1", "b1", "W2", "b2", "W3", "b3")}
with tempfile.TemporaryDirectory() as tmp:
    arq = Path(tmp) / "k.onnx"
    on.gravar_cabeca(arq, p)
    m = on.Modelo(arq)
    ok(all(np.array_equal(m.iniciais[k], p[k]) for k in p), "a cabeça gravada volta com os mesmos números")
    ok(m.entradas == ["input"] and m.saidas == ["score"], "entrada `input`, saída `score`")
    X = rng.standard_normal((50, 16, 96)).astype(np.float32)
    h = np.maximum(0, X.reshape(50, -1) @ p["W1"] + p["b1"])
    h = np.maximum(0, h @ p["W2"] + p["b2"])
    ref = 1 / (1 + np.exp(-(h @ p["W3"] + p["b3"])))
    got = on.Sessao(arq).run(None, {"input": X})[0]
    ok(got.shape == (50, 1) and float(np.abs(got - ref).max()) < 1e-5, "a nota do arquivo gravado bate com a conta à mão")
    try:
        import onnx
        onnx.checker.check_model(onnx.load(str(arq)))
        ok(True, "o pacote onnx aceita o arquivo gravado")
    except ImportError:
        print("(sem o pacote onnx aqui: pulei a checagem dele)")

    # 3. comparação com o onnxruntime, se tiver
    try:
        import onnxruntime as ort
    except ImportError:
        print("(sem onnxruntime aqui: pulei a comparação com ele)")
    else:
        M = ROOT / "static" / "device" / "models"
        x = (rng.standard_normal((20, 1760)) * 3000).astype(np.float32)
        a = ort.InferenceSession(str(M / "melspectrogram.onnx"), providers=["CPUExecutionProvider"]).run(None, {"input": x})[0]
        b = on.Sessao(M / "melspectrogram.onnx").run(None, {"input": x})[0]
        ok(float(np.abs(a - b).max()) < 1e-3, "mel igual ao onnxruntime")
        j = (rng.standard_normal((40, 76, 32, 1)) + 1).astype(np.float32)
        a = ort.InferenceSession(str(M / "embedding_model.onnx"), providers=["CPUExecutionProvider"]).run(None, {"input_1": j})[0]
        b = on.Sessao(M / "embedding_model.onnx").run(None, {"input_1": j})[0]
        ok(float(np.abs(a - b).max()) < 1e-3, "embedding igual ao onnxruntime")
        a = ort.InferenceSession(str(arq), providers=["CPUExecutionProvider"]).run(None, {"input": X})[0]
        ok(float(np.abs(a - got).max()) < 1e-5, "o onnxruntime abre a cabeça gravada e dá a mesma nota")

print("todos passaram" if not fail else f"{fail} falharam")
sys.exit(1 if fail else 0)
