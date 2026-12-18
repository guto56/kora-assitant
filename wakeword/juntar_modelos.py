#!/usr/bin/env python3
"""Junta vários kora.onnx (mesma entrada) num só, que dá a média das notas deles "antes do sigmoide".

Uma "comissão" de modelos treinados com sementes diferentes erra menos que cada um sozinho. O resultado
continua sendo o mesmo tipo de rede (Flatten, 3 Gemm, 2 Relu, Sigmoid): as camadas ocultas são postas
lado a lado, então roda igual no navegador (wakeword.js), no onnx_numpy.py e no aprendizado com o uso.

  python wakeword/juntar_modelos.py saida.onnx a.onnx b.onnx c.onnx
  python wakeword/juntar_modelos.py saida.onnx velho.onnx:0.4 novo.onnx:0.6   (pesos; o padrão é igual)
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from onnx_numpy import Modelo, gravar_cabeca  # noqa: E402


def juntar(saida, entradas, pesos=None):
    ps = [Modelo(e).iniciais for e in entradas]
    w = np.ones(len(ps)) if pesos is None else np.asarray(pesos, np.float64)
    w = w / w.sum()
    W1 = np.concatenate([p["W1"] for p in ps], axis=1)
    b1 = np.concatenate([p["b1"] for p in ps])
    h = [p["W2"].shape for p in ps]
    W2 = np.zeros((sum(a for a, _ in h), sum(b for _, b in h)), np.float32)
    b2 = np.concatenate([p["b2"] for p in ps])
    i = j = 0
    for p, (a, b) in zip(ps, h):
        W2[i: i + a, j: j + b] = p["W2"]
        i += a
        j += b
    W3 = np.concatenate([p["W3"] * wi for p, wi in zip(ps, w)], axis=0)
    b3 = np.sum([p["b3"] * wi for p, wi in zip(ps, w)], axis=0)
    gravar_cabeca(saida, {"W1": W1.astype(np.float32), "b1": b1.astype(np.float32), "W2": W2, "b2": b2.astype(np.float32),
                          "W3": W3.astype(np.float32), "b3": b3.astype(np.float32)}, produtor="kora_ww")


if __name__ == "__main__":
    if len(sys.argv) < 3:
        raise SystemExit(__doc__)
    arqs, pesos = [], []
    for a in sys.argv[2:]:
        nome, _, peso = a.rpartition(":") if a.rpartition(":")[2].replace(".", "", 1).isdigit() else (a, "", "1")
        arqs.append(nome)
        pesos.append(float(peso))
    juntar(sys.argv[1], arqs, pesos)
    print("gravado", sys.argv[1])
