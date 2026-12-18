"""Roda e grava os poucos modelos ONNX da Kora só com numpy (sem onnx nem onnxruntime).

Por que existe: o onnxruntime e o onnx demoram a sair para cada Python novo (no Python 3.15 ainda
não tinham versão), e o retreino do "Kora" (wakeword/aprender.py) precisa rodar no Mac que tiver.
O numpy sai cedo para cada Python, então o retreino usa só ele.

Cobre só o que os nossos modelos usam: melspectrogram.onnx e embedding_model.onnx (do openWakeWord)
e o kora.onnx (a cabeça). As notas batem com as do onnxruntime (tests/test_onnx_numpy.py confere).

    s = Sessao("static/device/models/kora.onnx")
    nota = s.run(None, {"input": janelas})[0]
"""
from __future__ import annotations

import struct
from pathlib import Path

import numpy as np

# ============================================================================ protobuf (o formato do .onnx)
_TIPOS = {1: np.float32, 2: np.uint8, 3: np.int8, 5: np.int16, 6: np.int32, 7: np.int64, 9: np.bool_,
          10: np.float16, 11: np.float64, 12: np.uint32, 13: np.uint64}


def _varint(b: bytes, i: int):
    v = s = 0
    while True:
        c = b[i]
        i += 1
        v |= (c & 0x7F) << s
        if c < 0x80:
            return v, i
        s += 7


def _campos(b: bytes):
    """Lista de (número do campo, tipo no fio, valor) de uma mensagem."""
    i, n, out = 0, len(b), []
    while i < n:
        chave, i = _varint(b, i)
        f, t = chave >> 3, chave & 7
        if t == 0:
            v, i = _varint(b, i)
        elif t == 1:
            v, i = b[i: i + 8], i + 8
        elif t == 2:
            ln, i = _varint(b, i)
            v, i = b[i: i + ln], i + ln
        elif t == 5:
            v, i = b[i: i + 4], i + 4
        else:
            raise ValueError(f"protobuf: tipo {t} não suportado")
        out.append((f, t, v))
    return out


def _int64(v: int) -> int:
    return v - (1 << 64) if v >= 1 << 63 else v


def _ints(campos, num):
    """Campo repetido de inteiros, empacotado ou não."""
    out = []
    for f, t, v in campos:
        if f != num:
            continue
        if t == 2:
            j = 0
            while j < len(v):
                x, j = _varint(v, j)
                out.append(_int64(x))
        else:
            out.append(_int64(v))
    return out


def _floats(campos, num):
    out = []
    for f, t, v in campos:
        if f == num:
            out.extend(struct.unpack(f"<{len(v) // 4}f", v))
    return out


def _texto(campos, num, padrao=""):
    for f, _, v in campos:
        if f == num:
            return v.decode()
    return padrao


def _tensor(b: bytes) -> tuple[str, np.ndarray]:
    c = _campos(b)
    dims = _ints(c, 1)
    tipo = next((v for f, _, v in c if f == 2), 1)
    dt = _TIPOS[tipo]
    nome = _texto(c, 8)
    if any(f == 13 for f, _, _ in c):
        raise ValueError(f"tensor {nome}: dados fora do arquivo não suportados")
    raw = next((v for f, _, v in c if f == 9), None)
    if raw is not None:
        a = np.frombuffer(raw, dtype=np.dtype(dt).newbyteorder("<")).astype(dt)
    elif tipo == 1:
        a = np.array(_floats(c, 4), np.float32)
    elif tipo == 7:
        a = np.array(_ints(c, 7), np.int64)
    else:
        a = np.array(_ints(c, 5), dt)
    return nome, a.reshape(dims)


def _atributo(b: bytes):
    c = _campos(b)
    nome = _texto(c, 1)
    tipo = next((v for f, _, v in c if f == 20), 0)
    if tipo == 1:
        return nome, _floats(c, 2)[0]
    if tipo == 2:
        return nome, _ints(c, 3)[0]
    if tipo == 3:
        return nome, next(v for f, _, v in c if f == 4).decode()
    if tipo == 4:
        return nome, _tensor(next(v for f, _, v in c if f == 5))[1]
    if tipo == 6:
        return nome, _floats(c, 7)
    if tipo == 7:
        return nome, _ints(c, 8)
    raise ValueError(f"atributo {nome}: tipo {tipo} não suportado")


class Modelo:
    def __init__(self, fonte):
        b = Path(fonte).read_bytes() if not isinstance(fonte, (bytes, bytearray)) else bytes(fonte)
        g = next(v for f, _, v in _campos(b) if f == 7)
        gc = _campos(g)
        self.iniciais = dict(_tensor(v) for f, _, v in gc if f == 5)
        self.nos = []
        for f, _, v in gc:
            if f != 1:
                continue
            nc = _campos(v)
            self.nos.append({
                "op": _texto(nc, 4),
                "entradas": [x.decode() for k, _, x in nc if k == 1],
                "saidas": [x.decode() for k, _, x in nc if k == 2],
                "attr": dict(_atributo(x) for k, _, x in nc if k == 5),
            })
        self.entradas = [_texto(_campos(v), 1) for f, _, v in gc if f == 11]
        self.entradas = [e for e in self.entradas if e not in self.iniciais]
        self.saidas = [_texto(_campos(v), 1) for f, _, v in gc if f == 12]


# ============================================================================ as operações
def _conv(x, w, b, a):
    k = list(a.get("kernel_shape", w.shape[2:]))
    nd = len(k)
    if a.get("group", 1) != 1:
        raise ValueError("Conv com group != 1 não suportado")
    if a.get("auto_pad", "NOTSET") not in ("NOTSET", "VALID"):
        raise ValueError("Conv com auto_pad não suportado")
    st = list(a.get("strides", [1] * nd))
    di = list(a.get("dilations", [1] * nd))
    pads = list(a.get("pads", [0] * (2 * nd)))
    if any(pads):
        x = np.pad(x, [(0, 0), (0, 0)] + [(pads[i], pads[i + nd]) for i in range(nd)])
    esp = x.shape[2:]
    sai = [(esp[i] - di[i] * (k[i] - 1) - 1) // st[i] + 1 for i in range(nd)]
    n, ci = x.shape[:2]
    co = w.shape[0]
    nk = int(np.prod(k))
    wm = w.reshape(co, ci * nk)
    xt = x.transpose(1, 0, *range(2, nd + 2))          # (C, N, ...): uma multiplicação de matriz só
    passo = max(1, int(16e6 // max(1, ci * nk * int(np.prod(sai)))))   # ~64 MB de colunas por vez
    out = np.empty((co, n, *sai), np.float32)
    for a0 in range(0, n, passo):
        a1 = min(n, a0 + passo)
        cols = np.empty((ci, nk, a1 - a0, *sai), np.float32)
        for j, off in enumerate(np.ndindex(*k)):
            fat = tuple(slice(off[i] * di[i], off[i] * di[i] + st[i] * (sai[i] - 1) + 1, st[i]) for i in range(nd))
            cols[:, j] = xt[(slice(None), slice(a0, a1)) + fat]
        out[:, a0:a1] = (wm @ cols.reshape(ci * nk, -1)).reshape(co, a1 - a0, *sai)
    if b is not None:
        out += b.reshape((co,) + (1,) * (nd + 1))
    return out.transpose(1, 0, *range(2, nd + 2))


def _maxpool(x, a):
    k = list(a["kernel_shape"])
    nd = len(k)
    st = list(a.get("strides", [1] * nd))
    pads = list(a.get("pads", [0] * (2 * nd)))
    if a.get("ceil_mode", 0) or any(a.get("dilations", [1] * nd)[i] != 1 for i in range(nd)):
        raise ValueError("MaxPool com ceil_mode/dilations não suportado")
    if any(pads):
        x = np.pad(x, [(0, 0), (0, 0)] + [(pads[i], pads[i + nd]) for i in range(nd)], constant_values=-np.inf)
    esp = x.shape[2:]
    sai = [(esp[i] - k[i]) // st[i] + 1 for i in range(nd)]
    out = None
    for off in np.ndindex(*k):
        fat = tuple(slice(off[i], off[i] + st[i] * (sai[i] - 1) + 1, st[i]) for i in range(nd))
        v = x[(slice(None), slice(None)) + fat]
        out = v.copy() if out is None else np.maximum(out, v)
    return out


def _reshape(x, forma):
    forma = [int(x.shape[i]) if (d == 0 and i < x.ndim) else int(d) for i, d in enumerate(forma)]
    return x.reshape(forma)


def _executar(op, e, a):
    """e: lista das entradas (None para entrada vazia). Devolve lista de saídas."""
    if op == "Constant":
        return [a["value"]]
    if op == "Unsqueeze":
        ax = [int(i) for i in (e[1] if len(e) > 1 and e[1] is not None else a["axes"])]
        x = e[0]
        r = x.ndim + len(ax)
        for i in sorted(i % r for i in ax):
            x = np.expand_dims(x, i)
        return [x]
    if op == "Conv":
        return [_conv(e[0], e[1], e[2] if len(e) > 2 else None, a)]
    if op == "Transpose":
        return [np.transpose(e[0], a.get("perm"))]
    if op in ("Add", "Sub", "Mul", "Div", "Pow"):
        f = {"Add": np.add, "Sub": np.subtract, "Mul": np.multiply, "Div": np.divide, "Pow": np.power}[op]
        r = f(e[0], e[1])
        return [r.astype(e[0].dtype, copy=False)]
    if op == "Max":
        r = e[0]
        for v in e[1:]:
            r = np.maximum(r, v)
        return [r]
    if op == "MatMul":
        return [np.matmul(e[0], e[1])]
    if op == "Clip":
        lo = e[1] if len(e) > 1 and e[1] is not None else a.get("min")
        hi = e[2] if len(e) > 2 and e[2] is not None else a.get("max")
        x = e[0]
        if lo is not None:
            x = np.maximum(x, lo)
        if hi is not None:
            x = np.minimum(x, hi)
        return [x.astype(e[0].dtype, copy=False)]
    if op == "Log":
        with np.errstate(divide="ignore"):
            return [np.log(e[0])]
    if op == "ReduceMax":
        ax = a.get("axes")
        return [np.max(e[0], axis=None if ax is None else tuple(ax), keepdims=bool(a.get("keepdims", 1)))]
    if op == "Cast":
        return [e[0].astype(_TIPOS[a["to"]])]
    if op == "Relu":
        return [np.maximum(e[0], 0).astype(e[0].dtype, copy=False)]
    if op == "LeakyRelu":
        al = np.float32(a.get("alpha", 0.01))
        return [np.maximum(e[0], e[0] * al) if al <= 1 else np.where(e[0] >= 0, e[0], e[0] * al)]
    if op == "Sigmoid":
        return [(1 / (1 + np.exp(-e[0]))).astype(e[0].dtype, copy=False)]
    if op == "MaxPool":
        return [_maxpool(e[0], a)]
    if op == "Reshape":
        return [_reshape(e[0], e[1])]
    if op == "Pad":
        if a.get("mode", "constant") != "constant":
            raise ValueError("Pad só no modo constant")
        p = [int(v) for v in e[1]]
        nd = e[0].ndim
        cv = e[2].item() if len(e) > 2 and e[2] is not None else 0
        return [np.pad(e[0], [(p[i], p[i + nd]) for i in range(nd)], constant_values=cv)]
    if op == "BatchNormalization":
        x, sc, bi, mu, var = e[:5]
        eps = a.get("epsilon", 1e-5)
        forma = (1, -1) + (1,) * (x.ndim - 2)
        f = (sc / np.sqrt(var + eps)).astype(np.float32)
        return [(x * f.reshape(forma) + (bi - mu * f).reshape(forma)).astype(np.float32)]
    if op == "Flatten":
        ax = a.get("axis", 1)
        return [e[0].reshape(int(np.prod(e[0].shape[:ax])), -1)]
    if op == "Gemm":
        A, B = e[0], e[1]
        if a.get("transA", 0):
            A = A.T
        if a.get("transB", 0):
            B = B.T
        r = a.get("alpha", 1.0) * (A @ B)
        if len(e) > 2 and e[2] is not None:
            r = r + a.get("beta", 1.0) * e[2]
        return [r.astype(np.float32)]
    raise ValueError(f"operação {op} não suportada")


class Sessao:
    """Igual ao uso que fazíamos do onnxruntime: run(nomes ou None, {entrada: array}).
    Aceita pedir saídas do meio do grafo (o mel usa isso)."""

    def __init__(self, fonte):
        self.m = Modelo(fonte)

    def run(self, nomes, feeds: dict):
        nomes = list(nomes) if nomes else list(self.m.saidas)
        vals = dict(self.m.iniciais)
        vals.update({k: np.asarray(v) for k, v in feeds.items()})
        uso = {}
        for no in self.m.nos:
            for x in no["entradas"]:
                uso[x] = uso.get(x, 0) + 1
        guardar = set(nomes) | set(self.m.iniciais)
        for no in self.m.nos:
            e = [vals[x] if x else None for x in no["entradas"]]
            for nome, v in zip(no["saidas"], _executar(no["op"], e, no["attr"])):
                vals[nome] = v
            for x in no["entradas"]:   # solta o que ninguém mais vai usar
                if x:
                    uso[x] -= 1
                    if uso[x] == 0 and x not in guardar:
                        vals.pop(x, None)
            if all(n in vals for n in nomes):
                break
        return [vals[n] for n in nomes]


# ============================================================================ gravar a cabeça (kora.onnx)
def _chave(f: int, t: int) -> bytes:
    return _vi((f << 3) | t)


def _vi(v: int) -> bytes:
    if v < 0:
        v += 1 << 64
    out = bytearray()
    while True:
        c = v & 0x7F
        v >>= 7
        if v:
            out.append(c | 0x80)
        else:
            out.append(c)
            return bytes(out)


def _ln(f: int, b: bytes) -> bytes:
    return _chave(f, 2) + _vi(len(b)) + b


def _txt(f: int, s: str) -> bytes:
    return _ln(f, s.encode())


def _num(f: int, v: int) -> bytes:
    return _chave(f, 0) + _vi(v)


def _tensor_pb(nome: str, a: np.ndarray) -> bytes:
    a = np.ascontiguousarray(a, dtype="<f4")
    dims = b"".join(_num(1, int(d)) for d in a.shape)
    return dims + _num(2, 1) + _txt(8, nome) + _ln(9, a.tobytes())


def _valor_pb(nome: str, dims) -> bytes:
    forma = b"".join(_ln(1, _txt(2, "N") if d is None else _num(1, int(d))) for d in dims)
    tensor = _num(1, 1) + _ln(2, forma)
    return _txt(1, nome) + _ln(2, _ln(1, tensor))


def _no_pb(op: str, ent, sai, attr_int=None) -> bytes:
    b = b"".join(_txt(1, x) for x in ent) + b"".join(_txt(2, x) for x in sai) + _txt(4, op)
    for k, v in (attr_int or {}).items():
        b += _ln(5, _txt(1, k) + _num(3, v) + _num(20, 2))
    return b


def gravar_cabeca(caminho, p: dict, n_emb: int = 16, dim: int = 96, produtor: str = "kora_aprender"):
    """Grava o kora.onnx da cabeça (Flatten, 3 Gemm, 2 Relu, Sigmoid), no mesmo formato que o
    wakeword/aprender.py gravava com o pacote onnx: entrada `input` (N, 16, 96), saída `score` (N, 1)."""
    nos = [("Flatten", ["input"], ["x"], {"axis": 1}),
           ("Gemm", ["x", "W1", "b1"], ["g1"], None), ("Relu", ["g1"], ["h1"], None),
           ("Gemm", ["h1", "W2", "b2"], ["g2"], None), ("Relu", ["g2"], ["h2"], None),
           ("Gemm", ["h2", "W3", "b3"], ["z"], None), ("Sigmoid", ["z"], ["score"], None)]
    g = b"".join(_ln(1, _no_pb(*n)) for n in nos) + _txt(2, "kora")
    g += b"".join(_ln(5, _tensor_pb(k, p[k])) for k in ("W1", "b1", "W2", "b2", "W3", "b3"))
    g += _ln(11, _valor_pb("input", [None, n_emb, dim])) + _ln(12, _valor_pb("score", [None, 1]))
    m = _num(1, 8) + _txt(2, produtor) + _ln(7, g) + _ln(8, _txt(1, "") + _num(2, 13))
    Path(caminho).write_bytes(m)
