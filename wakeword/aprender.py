#!/usr/bin/env python3
"""Retreino do "Kora" com o uso real da caixinha (roda sozinho de madrugada, chamado pelo servidor).

De onde vêm os exemplos: wakeword/dados/uso/ (guardados por kora/aprender.py)
  kora, perdido   acertos certos (a frase começava com "Kora", ou o Chrome ouviu "Kora" e o modelo
                  não acordou)
  provavel        "Agora," / "Cara," com pausa e o modelo confiante: entra no treino com meio peso,
                  mas nunca no teste
  nao             falso disparo: a frase não tinha nada parecido com "Kora"
  duvida          não entra como "Kora" nem como falso disparo; só a fala depois do disparo é usada
                  como fala comum

O que ele faz:
  1. Separa 1 em cada 4 trechos (sempre os mesmos, pelo id) para o teste. Esses nunca são treinados.
  2. Transforma os outros em janelas de 2 s, igual a caixinha faz ao vivo, com 3 versões de cada
     (original, mais baixo com ruído, mais alto com chiado).
  3. Parte do modelo atual da caixinha e ajusta só a cabeça (o kora.onnx, ~150 mil números),
     preso perto do modelo atual para não esquecer o que já sabia.
  4. Compara o modelo atual e o novo nos trechos de teste e nas duas falas de referência
     (tests/fixtures). Só troca se o novo acertar pelo menos o mesmo, disparar no máximo o mesmo
     e ficar melhor em alguma coisa.

  python wakeword/aprender.py treinar     # o servidor chama isto uma vez por dia
  python wakeword/aprender.py resumo      # quantos trechos de cada tipo

Precisa só de numpy (wakeword/requirements-aprender.txt; o ./kora.sh instala). Os modelos .onnx rodam
num leitor próprio em numpy (wakeword/onnx_numpy.py), porque o onnxruntime demora a sair para cada
Python novo (no 3.15 ainda não tinha).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
import wave
import zlib
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))   # para achar o onnx_numpy.py

AQUI = Path(__file__).resolve().parent
RAIZ = AQUI.parent
MODELOS = RAIZ / "static" / "device" / "models"
BASE = MODELOS / "kora.onnx"
FIXTURES = [RAIZ / "tests" / "fixtures" / "so-kora.wav", RAIZ / "tests" / "fixtures" / "fala-kora.wav"]
SR = 16000
N_EMB = 16
LIMIAR = 0.7           # perto da sensibilidade "média" da caixinha (0.67): um pouco de folga
POS_CERTOS = {"kora", "perdido"}
POS_TREINO = {"kora", "perdido", "provavel"}


def caminhos():
    dados = Path(os.getenv("KORA_DADOS_APRENDER") or AQUI / "dados")
    md = dados / "modelo"
    return {"dados": dados, "uso": dados / "uso", "dir": md, "aprendido": md / "kora.onnx", "estado": md / "estado.json"}


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def hash_arquivo(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()[:16]


def ler_json(p: Path) -> dict:
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return {}


def modelo_atual(c) -> Path:
    """Igual ao kora/aprender.py: o aprendido só vale se veio do kora.onnx base que está aqui."""
    if c["aprendido"].exists() and ler_json(c["estado"]).get("base_hash") == hash_arquivo(BASE):
        return c["aprendido"]
    return BASE


def ler_wav(path) -> "np.ndarray":
    import numpy as np
    with wave.open(str(path)) as w:
        if w.getframerate() != SR or w.getsampwidth() != 2:
            raise ValueError(f"{path}: precisa ser WAV 16 kHz 16 bits")
        x = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
        if w.getnchannels() > 1:
            x = x.reshape(-1, w.getnchannels()).mean(1)
    return x


def no_teste(ident: str) -> bool:
    """1 em cada 4, sempre os mesmos: o teste nunca é treinado."""
    return zlib.crc32(ident.encode()) % 4 == 0


def carregar(c) -> list[dict]:
    out = []
    for j in sorted(c["uso"].glob("*/*.json")):
        m = ler_json(j)
        w = j.with_suffix(".wav")
        if m.get("id") and m.get("rotulo") and w.exists():
            m["_wav"] = w
            # mesma regra do servidor: nota com folga acima do limiar nunca vira negativo
            if m["rotulo"] == "nao" and m.get("nota") is not None and round(float(m["nota"]), 3) >= round(
                    float(m.get("limiar") or 0.7) + float(os.getenv("KORA_WAKE_MARGEM", "0.03")), 3):
                m["rotulo"] = "duvida"
            out.append(m)
    return out


# ============================================================================ features (iguais à caixinha)
class Features:
    """Mesmo cálculo do wakeword/kora_ww.py e da página: mel em pedaços de 80 ms, cada pedaço
    com o próprio piso de -80 dB, depois o embedding do openWakeWord a cada 80 ms."""

    def __init__(self):
        from onnx_numpy import Sessao
        self.mel = Sessao(MODELOS / "melspectrogram.onnx")
        corte = next(n for n in self.mel.m.nos if n["op"] == "ReduceMax")
        self._db = corte["entradas"][0]
        self.emb = Sessao(MODELOS / "embedding_model.onnx")
        self.versao = hash_arquivo(MODELOS / "melspectrogram.onnx")[:8] + hash_arquivo(MODELOS / "embedding_model.onnx")[:8]

    def fluxo(self, x):
        """Áudio -> (embeddings a cada 80 ms (n, 96), número do pedaço de cada um, contando de 1)."""
        import numpy as np
        x = np.concatenate([np.zeros(480, np.float32), x.astype(np.float32)])
        n_ch = (len(x) - 480) // 1280
        idx = np.arange(n_ch)[:, None] * 1280 + np.arange(1760)[None]
        ch = (x[idx] * 32767).astype(np.float32)
        mels = []
        for i in range(0, len(ch), 1024):
            db = self.mel.run([self._db], {"input": ch[i: i + 1024]})[0]
            piso = db.reshape(len(db), -1).max(axis=1) - 80.0
            db = np.maximum(db, piso[:, None, None, None])
            mels.append((db[:, 0] / 10 + 2).reshape(-1, 32))
        mel = np.concatenate(mels)
        fins = np.arange(80, len(mel) + 1, 8)
        jan = np.stack([mel[f - 76: f] for f in fins]).reshape(-1, 76, 32, 1).astype(np.float32)
        emb = np.concatenate([self.emb.run(None, {"input_1": jan[i: i + 256]})[0] for i in range(0, len(jan), 256)])
        return emb.reshape(len(fins), 96), fins // 8


PAD_ANTES, PAD_DEPOIS = 1.0, 0.6


def janelas(feats: Features, x, cache: Path | None = None):
    """Janelas de 2 s (16 embeddings), uma a cada 80 ms, como ao vivo (a caixinha já estava ouvindo
    antes da fala). Devolve (J (n, 16, 96), fim de cada janela em segundos desde o início do trecho).
    Com `cache`, guarda os embeddings ao lado do trecho (são o passo lento) e reaproveita na próxima noite."""
    import numpy as np
    emb = ch = None
    if cache is not None and cache.exists():
        try:
            d = np.load(cache)
            if str(d["versao"]) == feats.versao and int(d["n"]) == len(x):
                emb, ch = d["emb"], d["ch"]
        except Exception:
            emb = None
    if emb is None:
        xp = np.concatenate([np.zeros(int(PAD_ANTES * SR), np.float32), x, np.zeros(int(PAD_DEPOIS * SR), np.float32)])
        emb, ch = feats.fluxo(xp)
        if cache is not None:
            try:
                tmp = cache.with_name(cache.name + ".tmp.npz")
                np.savez(tmp, emb=emb.astype(np.float32), ch=ch, versao=feats.versao, n=len(x))
                os.replace(tmp, cache)
            except OSError:
                pass
    J = np.lib.stride_tricks.sliding_window_view(emb, (N_EMB, 96))[:, 0]
    t = (ch[N_EMB - 1:] * 1280 - 480) / SR - PAD_ANTES
    return J.astype(np.float32), t


def fim_da_primeira_palavra(x) -> float:
    """Para os "perdidos" (o "Kora" está no começo, mas não se sabe onde termina): primeira pausa
    de 80 ms depois de 0,25 s de fala; sem pausa, 0,6 s depois do começo da fala."""
    import numpy as np
    q = int(0.01 * SR)
    n = len(x) // q
    if n < 5:
        return 0.5
    e = 20 * np.log10(np.sqrt((x[: n * q].reshape(n, q) ** 2).mean(1)) + 1e-6)
    lim = max(e.max() - 30, np.percentile(e, 10) + 6)
    voz = e > lim
    ini = int(np.argmax(voz)) if voz.any() else 0
    quietos = 0
    for k in range(ini + 25, min(n, ini + 120)):
        quietos = quietos + 1 if not voz[k] else 0
        if quietos >= 8:
            return (k - 7) * q / SR
    return ini * q / SR + 0.6


def ancora(m: dict, x) -> float:
    """Onde o "Kora" termina no trecho (segundos)."""
    if m.get("tipo") == "disparo" and m.get("disparo_s") is not None:
        return float(m["disparo_s"])
    return fim_da_primeira_palavra(x)


def rotular_janelas(m: dict, t, a: float, dur: float):
    """Para cada janela: (y, peso, grupo). grupo: 'pos', 'neg' (fala comum ou falso disparo) ou None (não usa)."""
    import numpy as np
    r = m["rotulo"]
    y = np.zeros(len(t), np.float32)
    w = np.zeros(len(t), np.float32)
    g = np.array([None] * len(t), dtype=object)
    dentro = (t >= 0.25) & (t <= dur + 0.3)
    depois = (t >= a + 1.0) & dentro                     # a fala depois do "Kora" (o comando)
    if r in POS_TREINO:
        lo, hi = (a - 0.08, a + 0.24) if m.get("tipo") == "perdido" else (a - 0.16, a + 0.16)
        pos = (t >= lo) & (t <= hi)
        y[pos], w[pos], g[pos] = 1, (0.5 if r == "provavel" else 1.0), "pos"
        antes = (t <= a - 0.35) & dentro                  # no meio do "Kora": ainda não é para acordar
        neg = depois | antes
        w[neg], g[neg] = 1.0, "neg"
    elif r == "nao":
        w[dentro], g[dentro] = 1.0, "neg"
        perto = dentro & (np.abs(t - a) <= 0.24)          # onde o modelo errou: pesa o dobro
        w[perto] = 2.0
    else:                                                 # dúvida: só a fala depois do disparo
        w[depois], g[depois] = 1.0, "neg"
    return y, w, g


def variacoes(x, rng):
    """Original, mais baixo com ruído rosa, mais alto com chiado."""
    import numpy as np
    rms = np.sqrt((x ** 2).mean()) + 1e-6
    f = np.fft.rfftfreq(len(x), 1 / SR)
    rosa = np.fft.irfft(np.fft.rfft(rng.standard_normal(len(x))) / np.sqrt(np.maximum(f, 20)), len(x)).astype(np.float32)
    rosa *= rms / (np.sqrt((rosa ** 2).mean()) + 1e-9) * 10 ** (-rng.uniform(15, 25) / 20)
    branco = rng.standard_normal(len(x)).astype(np.float32) * rms * 10 ** (-rng.uniform(25, 35) / 20)
    return [x, 0.35 * x + 0.35 * rosa, np.clip(1.8 * x + branco, -1, 1)]


def montar(feats, exs, rng, aumentar: bool):
    """Junta as janelas de vários trechos. Devolve X, y, w e, para o teste, as 'unidades'."""
    import numpy as np
    Xs, ys, ws, unidades = [], [], [], []
    base = 0
    for m in exs:
        try:
            x = ler_wav(m["_wav"])
        except Exception as e:
            log("pulei", m.get("id"), e)
            continue
        dur = len(x) / SR
        a = ancora(m, x)
        # o ruído de cada trecho é sempre o mesmo (semente pelo id), assim os embeddings ficam guardados
        rv = np.random.default_rng(zlib.crc32(str(m.get("id")).encode()))
        for k, v in enumerate(variacoes(x, rv) if aumentar else [x]):
            J, t = janelas(feats, v, Path(m["_wav"]).with_suffix(f".emb{k}.npz"))
            y, w, g = rotular_janelas(m, t, a, dur)
            usar = g != None  # noqa: E711
            if not usar.any():
                continue
            Xs.append(J[usar]); ys.append(y[usar]); ws.append(w[usar])
            if k == 0:
                idx = np.nonzero(usar)[0]
                gg = g[usar]
                if m["rotulo"] in POS_CERTOS and (gg == "pos").any():
                    unidades.append(("pos", m["id"], base + np.nonzero(gg == "pos")[0]))
                if m["rotulo"] == "nao":
                    unidades.append(("neg", m["id"], base + np.arange(len(idx))))
                elif (gg == "neg").sum() >= 3:
                    depois = (t[idx] >= a + 1.0) & (gg == "neg")
                    if depois.sum() >= 3:
                        unidades.append(("neg", m["id"] + ":depois", base + np.nonzero(depois)[0]))
            base += int(usar.sum())
    if not Xs:
        return None
    return np.concatenate(Xs), np.concatenate(ys), np.concatenate(ws), unidades


# ============================================================================ a cabeça (numpy, mesmo formato do kora_ww.py)
class Cabeca:
    def __init__(self, p: dict, mu, sd):
        import numpy as np
        self.p = {k: v.astype(np.float32).copy() for k, v in p.items()}
        self.mu, self.sd = mu.astype(np.float32), sd.astype(np.float32)
        self.p0 = {k: v.copy() for k, v in self.p.items()}
        self.m = {k: np.zeros_like(v) for k, v in self.p.items()}
        self.v = {k: np.zeros_like(v) for k, v in self.p.items()}
        self.t = 0

    @classmethod
    def de_onnx(cls, caminho: Path, X):
        """Lê o kora.onnx (a normalização está dentro de W1) e separa de novo com a média e o desvio
        destes dados: o resultado é exatamente o mesmo modelo, só que bom de ajustar."""
        import numpy as np
        from onnx_numpy import Modelo
        ini = Modelo(caminho).iniciais
        X = X.reshape(len(X), -1)
        mu, sd = X.mean(0), X.std(0) + 1e-3
        p = {k: ini[k] for k in ("W1", "b1", "W2", "b2", "W3", "b3")}
        p["b1"] = ini["b1"] + mu @ ini["W1"]
        p["W1"] = ini["W1"] * sd[:, None]
        return cls(p, mu, sd)

    def forward(self, x, treino=False, drop=0.0, rng=None):
        import numpy as np
        p = self.p
        x = (x - self.mu) / self.sd
        h1 = np.maximum(0, x @ p["W1"] + p["b1"])
        m1 = (rng.random(h1.shape) > drop) / (1 - drop) if treino and drop else None
        if m1 is not None:
            h1 = h1 * m1
        h2 = np.maximum(0, h1 @ p["W2"] + p["b2"])
        m2 = (rng.random(h2.shape) > drop) / (1 - drop) if treino and drop else None
        if m2 is not None:
            h2 = h2 * m2
        return (h2 @ p["W3"] + p["b3"])[:, 0], (x, h1, h2, m1, m2)

    def prever(self, x):
        import numpy as np
        x = x.reshape(len(x), -1).astype(np.float32)
        return 1 / (1 + np.exp(-self.forward(x)[0]))

    def passo(self, x, y, w, lr, drop, rng, ancora_l2):
        import numpy as np
        z, (x, h1, h2, m1, m2) = self.forward(x, True, drop, rng)
        pr = 1 / (1 + np.exp(-z))
        dz = (w * (pr - y) / np.sum(w))[:, None].astype(np.float32)
        p = self.p
        g = {"W3": h2.T @ dz, "b3": dz.sum(0)}
        dh2 = dz @ p["W3"].T * (h2 > 0)
        if m2 is not None:
            dh2 = dh2 * m2
        g["W2"], g["b2"] = h1.T @ dh2, dh2.sum(0)
        dh1 = dh2 @ p["W2"].T * (h1 > 0)
        if m1 is not None:
            dh1 = dh1 * m1
        g["W1"], g["b1"] = x.T @ dh1, dh1.sum(0)
        self.t += 1
        for k in p:
            gk = g[k] + ancora_l2 * (p[k] - self.p0[k])   # preso perto do modelo atual
            self.m[k] = 0.9 * self.m[k] + 0.1 * gk
            self.v[k] = 0.999 * self.v[k] + 0.001 * gk * gk
            mh = self.m[k] / (1 - 0.9 ** self.t)
            vh = self.v[k] / (1 - 0.999 ** self.t)
            p[k] -= (lr * mh / (np.sqrt(vh) + 1e-8)).astype(np.float32)
        return float(np.sum(w * (np.logaddexp(0, z) - y * z)) / np.sum(w))

    def exportar(self, caminho: Path):
        from onnx_numpy import gravar_cabeca
        p = dict(self.p)
        p["W1"] = self.p["W1"] / self.sd[:, None]
        p["b1"] = self.p["b1"] - (self.mu / self.sd) @ self.p["W1"]
        gravar_cabeca(caminho, p, N_EMB, 96)


def ajustar(net: Cabeca, X, y, w, rng, epocas=25, lr=3e-4, lote=256, drop=0.1, ancora_l2=1e-3, peso_neg=3.0):
    import numpy as np
    X = X.reshape(len(X), -1).astype(np.float32)
    pos, neg = w[y == 1].sum(), w[y == 0].sum()
    if pos > 0 and neg > 0:   # um falso disparo pesa `peso_neg` vezes mais que perder um "Kora", no total
        w = np.where(y == 1, w, w * peso_neg * pos / neg).astype(np.float32)
    for ep in range(epocas):
        lr_ep = lr * 0.5 * (1 + np.cos(np.pi * ep / epocas))
        ordem = rng.permutation(len(X))
        perdas = [net.passo(X[b], y[b], w[b], lr_ep, drop, rng, ancora_l2) for b in
                  (ordem[i: i + lote] for i in range(0, len(ordem), lote))]
        if ep in (0, epocas - 1):
            log(f"época {ep + 1}/{epocas} perda {np.mean(perdas):.4f}")
    return net


# ============================================================================ comparar e decidir
def pontuar(caminho: Path, X):
    import numpy as np
    from onnx_numpy import Sessao
    s = Sessao(caminho)
    X = X.astype(np.float32)
    return np.concatenate([s.run(None, {"input": X[i: i + 4096]})[0][:, 0] for i in range(0, len(X), 4096)]) if len(X) else np.zeros(0)


def medir(caminho: Path, teste, feats, fixtures_janelas, fluxo_sintetico=None) -> dict:
    import numpy as np
    X, y, _, unidades = teste
    sc = pontuar(caminho, X)
    pos_u = [sc[i].max() for k, _, i in unidades if k == "pos"]
    neg_u = [sc[i].max() for k, _, i in unidades if k == "neg"]
    ip = np.concatenate([i for k, _, i in unidades if k == "pos"] or [np.zeros(0, int)])
    ineg = np.concatenate([i for k, _, i in unidades if k == "neg"] or [np.zeros(0, int)])
    r = {
        "n_pos": len(pos_u), "n_neg": len(neg_u),
        "acerto": round(float(np.mean([s >= LIMIAR for s in pos_u])), 3) if pos_u else None,
        "falsos": round(float(np.mean([s >= LIMIAR for s in neg_u])), 3) if neg_u else None,
        "separacao": round(float((sc[ip].mean() if len(ip) else 0) - (sc[ineg].mean() if len(ineg) else 0)), 4),
        "fixtures": {n: round(float(pontuar(caminho, J).max()), 3) for n, J in fixtures_janelas.items()},
    }
    if fluxo_sintetico is not None:
        E, horas = fluxo_sintetico
        s = pontuar(caminho, E)
        disparos, i = 0, 0
        while i < len(s):           # como a caixinha: dispara e fica surda 2 s
            if s[i] >= LIMIAR:
                disparos += 1
                i += 25
            else:
                i += 1
        r["falsos_por_hora_sintetico"] = round(disparos / horas, 1)
    return r


def decidir(atual: dict, novo: dict) -> tuple[bool, str]:
    """Só troca se o novo for melhor nos trechos de teste (que nunca foram treinados)."""
    if novo["n_pos"] < 2 or novo["n_neg"] < 2:
        return False, (f"poucos trechos separados para o teste ({novo['n_pos']} acertos e {novo['n_neg']} sem Kora; "
                       "precisa de 2 de cada)")
    for nome, s in atual.get("fixtures", {}).items():
        if s >= LIMIAR and novo.get("fixtures", {}).get(nome, 0) < LIMIAR:
            return False, f"o novo deixou de reconhecer a voz de referência {nome}"
    fa, fn = atual.get("falsos_por_hora_sintetico"), novo.get("falsos_por_hora_sintetico")
    if fa is not None and fn is not None and fn > fa * 1.25 + 2:
        return False, f"o novo dispara mais na fala sintética ({fn} contra {fa} por hora)"
    if novo["acerto"] < atual["acerto"]:
        return False, f"o novo acertou menos ({novo['acerto']:.0%} contra {atual['acerto']:.0%})"
    if novo["falsos"] > atual["falsos"]:
        return False, f"o novo disparou mais em falas sem Kora ({novo['falsos']:.0%} contra {atual['falsos']:.0%})"
    if novo["acerto"] > atual["acerto"] or novo["falsos"] < atual["falsos"]:
        return True, (f"acerto {atual['acerto']:.0%} → {novo['acerto']:.0%}, "
                      f"disparos sem Kora {atual['falsos']:.0%} → {novo['falsos']:.0%}")
    if novo["separacao"] >= atual["separacao"] + 0.02:
        return True, f"mesmos acertos, mas separa melhor o Kora do resto ({atual['separacao']:.2f} → {novo['separacao']:.2f})"
    return False, "o novo não ficou melhor que o atual"


# ============================================================================ treinar
RESULTADO_FALTA = "Preparando o aprendizado: ainda falta uma peça neste computador. Vou tentar de novo sozinha."


def registrar(c, item: dict, trocou_para: Path | None = None):
    c["dir"].mkdir(parents=True, exist_ok=True)
    estado = ler_json(c["estado"])
    item = {"quando": datetime.now().isoformat(timespec="seconds"), **item}
    estado["historico"] = (estado.get("historico", []) + [item])[-30:]
    if trocou_para is not None:
        estado["base_hash"] = hash_arquivo(BASE)
        estado["trocado_em"] = item["quando"]
    tmp = c["estado"].with_suffix(".tmp")
    tmp.write_text(json.dumps(estado, ensure_ascii=False, indent=1))
    os.replace(tmp, c["estado"])
    log("resultado:", item.get("resultado"))


def replay(c, rng, n=15000):
    """Se você já treinou do zero neste Mac (kora_ww.py), mistura um pouco desses exemplos sintéticos
    para o modelo não esquecer as outras vozes. Sem eles, segue só com o uso real."""
    import numpy as np
    Xs, ys = [], []
    f = c["dados"] / "feat_treino.npz"
    if f.exists():
        d = np.load(f)
        i = rng.choice(len(d["y"]), min(n, len(d["y"])), replace=False)
        Xs.append(d["X"][i].astype(np.float32)); ys.append(d["y"][i].astype(np.float32))
    f = c["dados"] / "fluxo_neg_treino.npz"
    if f.exists():
        E = np.load(f)["E"].astype(np.float32)
        J = np.lib.stride_tricks.sliding_window_view(E, (N_EMB, 96))[:, 0]
        i = rng.choice(len(J), min(n, len(J)), replace=False)
        Xs.append(J[i]); ys.append(np.zeros(len(i), np.float32))
    if not Xs:
        return None
    return np.concatenate(Xs), np.concatenate(ys)


def treinar(args) -> int:
    import numpy as np
    c = caminhos()
    exs = carregar(c)
    usados = [m for m in exs if m["rotulo"] in POS_TREINO | {"nao", "duvida"}]
    treino = [m for m in usados if not no_teste(m["id"])]
    teste = [m for m in usados if no_teste(m["id"]) and m["rotulo"] != "provavel"]
    n_pos = sum(m["rotulo"] in POS_TREINO for m in treino)
    n_neg = sum(m["rotulo"] in ("nao", "duvida") or m["rotulo"] in POS_TREINO for m in treino)
    base_info = {"trechos": len(exs), "treino": len(treino), "teste": len(teste),
                 "rotulos": {r: sum(m["rotulo"] == r for m in exs) for r in ("kora", "provavel", "perdido", "nao", "duvida")}}
    if n_pos < args.min_pos or sum(m["rotulo"] == "nao" for m in treino) + n_pos < args.min_pos * 2 or not teste:
        registrar(c, {**base_info, "trocou": False,
                      "resultado": f"ainda poucos exemplos ({n_pos} acertos no treino, {len(teste)} no teste); espero juntar mais"})
        return 0
    rng = np.random.default_rng(args.seed)
    t0 = time.time()
    feats = Features()
    log(f"{len(treino)} trechos para treinar, {len(teste)} para testar")
    tr = montar(feats, treino, rng, aumentar=True)
    te = montar(feats, teste, rng, aumentar=False)
    if tr is None or te is None:
        registrar(c, {**base_info, "trocou": False, "resultado": "nenhuma janela útil nos trechos"})
        return 0
    X, y, w, _ = tr
    rp = replay(c, rng)
    if rp is not None:
        X = np.concatenate([X, rp[0]]); y = np.concatenate([y, rp[1]]); w = np.concatenate([w, np.full(len(rp[1]), 0.5, np.float32)])
        log(f"misturei {len(rp[1])} janelas sintéticas do treino original")
    log(f"treino: {len(X)} janelas ({int((y == 1).sum())} com Kora)")
    atual = modelo_atual(c)
    net = Cabeca.de_onnx(atual, X)
    ajustar(net, X, y, w, rng, epocas=args.epocas, lr=args.lr)
    c["dir"].mkdir(parents=True, exist_ok=True)
    cand = c["dir"] / "candidato.onnx"
    net.exportar(cand)

    fx = {}
    for f in FIXTURES:
        if f.exists():
            fx[f.name] = janelas(feats, ler_wav(f))[0]
    sint = None
    fv = c["dados"] / "fluxo_neg_val.npz"
    if fv.exists():
        d = np.load(fv)
        sint = (np.lib.stride_tricks.sliding_window_view(d["E"].astype(np.float32), (N_EMB, 96))[:, 0], float(d["horas"]))
    m_atual = medir(atual, te, feats, fx, sint)
    m_novo = medir(cand, te, feats, fx, sint)
    trocar, motivo = decidir(m_atual, m_novo)
    log("atual:", json.dumps(m_atual, ensure_ascii=False))
    log("novo: ", json.dumps(m_novo, ensure_ascii=False))
    if trocar:
        os.replace(cand, c["aprendido"])
    else:
        cand.unlink(missing_ok=True)
    registrar(c, {**base_info, "trocou": trocar, "partiu_de": "aprendido" if atual != BASE else "original",
                  "atual": m_atual, "novo": m_novo, "segundos": round(time.time() - t0),
                  "resultado": ("troquei o modelo: " if trocar else "mantive o modelo: ") + motivo},
              c["aprendido"] if trocar else None)
    return 0


def resumo(_args) -> int:
    c = caminhos()
    exs = carregar(c)
    cont = {}
    for m in exs:
        cont[m["rotulo"]] = cont.get(m["rotulo"], 0) + 1
    print(json.dumps({"trechos": len(exs), "rotulos": cont, "modelo": str(modelo_atual(c).relative_to(RAIZ))
                      if modelo_atual(c).is_relative_to(RAIZ) else str(modelo_atual(c)),
                      "ultimo": (ler_json(c["estado"]).get("historico") or [None])[-1]}, ensure_ascii=False, indent=1))
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("etapa", choices=["treinar", "resumo"])
    ap.add_argument("--epocas", type=int, default=25)
    ap.add_argument("--lr", type=float, default=3e-4)
    ap.add_argument("--seed", type=int, default=11)
    ap.add_argument("--min-pos", type=int, default=3, help="mínimo de acertos no treino para tentar")
    args = ap.parse_args()
    try:
        import numpy  # noqa: F401
    except ImportError as e:
        c = caminhos()
        # Texto para quem usa a caixinha: nada de comando aqui. O ./kora.sh instala a peça que falta
        # e o servidor tenta de novo sozinho quando ela aparece (campo "falta").
        registrar(c, {"trocou": False, "falta": e.name, "resultado": RESULTADO_FALTA})
        return 1
    if args.etapa == "treinar" and hasattr(os, "nice"):
        try:
            os.nice(10)   # treina sem atrapalhar a caixinha (o servidor roda isto de madrugada)
        except OSError:
            pass
    return {"treinar": treinar, "resumo": resumo}[args.etapa](args)


if __name__ == "__main__":
    sys.exit(main())
