#!/usr/bin/env python3
"""Treino da wake word "Kora" no formato do openWakeWord.

Como funciona (mesmo esquema do openWakeWord):
  áudio 16 kHz -> melspectrogram.onnx -> embedding_model.onnx (modelo de fala do Google, congelado)
  -> 16 embeddings de 96 números (~2 s de som) -> classificador pequeno treinado aqui -> 0..1
Só o classificador é treinado; os dois primeiros modelos vêm prontos do openWakeWord.

Etapas (rode na ordem, ou `tudo`):
  vozes      gera as falas sintéticas (espeak-ng + MBROLA; Piper e gravações suas se tiver)
  features   aumenta (eco de sala, ruído, outra "pessoa") e transforma em embeddings
  treinar    treina o classificador e exporta kora.onnx
  avaliar    mede acerto e falsos disparos no conjunto de teste (vozes que o treino nunca ouviu)

Exemplo:
  python wakeword/kora_ww.py tudo
  python wakeword/kora_ww.py tudo --piper ~/piper-vozes      # com vozes neurais do Piper
  python wakeword/kora_ww.py tudo --gravacoes wakeword/dados/gravacoes

Tudo é determinístico pela --seed. Nada aqui baixa coisa da internet.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import pickle
import random
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
import onnxruntime as ort
import soundfile as sf
from scipy import signal

AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI))
import frases as F  # noqa: E402

SR = 16000
JANELA = 32000          # 2,0 s: dá exatamente 16 embeddings, o que o classificador vê
N_EMB = 16
BASE = AQUI.parent / "static" / "device" / "models"  # melspectrogram.onnx e embedding_model.onnx do openWakeWord
DADOS = AQUI / "dados"


# ============================================================================ util
def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def ler_wav(path) -> np.ndarray:
    x, sr = sf.read(str(path), dtype="float32", always_2d=True)
    x = x.mean(axis=1)
    if sr != SR:
        g = np.gcd(sr, SR)
        x = signal.resample_poly(x, SR // g, sr // g).astype(np.float32)
    return x


def aparar(x: np.ndarray, limiar_db: float = -40) -> np.ndarray:
    """Tira o silêncio do começo e do fim (pelo nível em janelas de 10 ms)."""
    if len(x) < 320:
        return x
    n = len(x) // 160
    e = np.sqrt((x[: n * 160].reshape(n, 160) ** 2).mean(axis=1) + 1e-12)
    ref = e.max()
    ok = np.where(20 * np.log10(e / ref + 1e-12) > limiar_db)[0]
    if not len(ok):
        return x
    a, b = max(0, ok[0] - 2) * 160, min(len(x), (ok[-1] + 3) * 160)
    return x[a:b]


def normalizar(x: np.ndarray, pico: float = 0.5) -> np.ndarray:
    m = np.abs(x).max() + 1e-9
    return (x / m * pico).astype(np.float32)


# ============================================================================ vozes (TTS)
def variantes_espeak() -> list[str]:
    for d in ["/usr/lib/x86_64-linux-gnu/espeak-ng-data/voices/!v", "/usr/lib/aarch64-linux-gnu/espeak-ng-data/voices/!v",
              "/usr/share/espeak-ng-data/voices/!v", "/opt/homebrew/share/espeak-ng-data/voices/!v",
              "/usr/local/share/espeak-ng-data/voices/!v"]:
        if os.path.isdir(d):
            return sorted(os.listdir(d))
    try:
        out = subprocess.run(["espeak-ng", "--voices=variant"], capture_output=True, text=True).stdout
        return sorted({ln.split()[3].split("/")[-1] for ln in out.splitlines()[1:] if len(ln.split()) > 3})
    except Exception:
        return []


def vozes_mbrola() -> list[str]:
    try:
        out = subprocess.run(["espeak-ng", "--voices=mb"], capture_output=True, text=True).stdout
    except FileNotFoundError:
        return []
    achadas = []
    for ln in out.splitlines()[1:]:
        p = ln.split()
        if len(p) > 4 and p[4].split("/")[-1] in ("mb-br1", "mb-br2", "mb-br3", "mb-br4", "mb-pt1"):
            nome = p[4].split("/")[-1]
            dados = nome.replace("mb-", "")
            if glob.glob(f"/usr/share/mbrola/{dados}*") or glob.glob(f"/usr/share/mbrola/*/{dados}*") \
                    or glob.glob(f"/opt/homebrew/share/mbrola/{dados}*"):
                achadas.append(nome)
    return sorted(achadas)


def espeak(texto: str, voz: str, vel: int, tom: int, tmp: str) -> np.ndarray | None:
    out = os.path.join(tmp, "e.wav")
    r = subprocess.run(["espeak-ng", "-v", voz, "-s", str(vel), "-p", str(tom), "-w", out, texto],
                       capture_output=True)
    if r.returncode or not os.path.exists(out) or os.path.getsize(out) < 1000:
        return None
    return ler_wav(out)


class Piper:
    """Vozes neurais do Piper (opcional): pasta com arquivos .onnx + .onnx.json.
    Vozes boas para isto: pt_BR-faber-medium, pt_BR-cadu-medium, pt_BR-jeff-medium, pt_BR-edresson-low,
    e a en_US-libritts_r-medium (900 falantes, com sotaque)."""

    def __init__(self, pasta: str):
        from piper import PiperVoice  # pip install piper-tts
        self.vozes = []
        for f in sorted(glob.glob(os.path.join(os.path.expanduser(pasta), "*.onnx"))):
            v = PiperVoice.load(f)
            n = int(getattr(v.config, "num_speakers", 1) or 1)
            self.vozes.append((Path(f).stem, v, n))
        if not self.vozes:
            raise SystemExit(f"nenhuma voz .onnx em {pasta}")

    def falar(self, texto, voz, falante, rng) -> np.ndarray:
        import wave
        _, v, _ = voz
        with tempfile.NamedTemporaryFile(suffix=".wav") as t:
            with wave.open(t.name, "wb") as w:
                try:  # piper-tts >= 1.3
                    from piper import SynthesisConfig
                    cfg = SynthesisConfig(speaker_id=falante, length_scale=rng.uniform(0.8, 1.3),
                                          noise_scale=rng.uniform(0.5, 0.9), noise_w_scale=rng.uniform(0.6, 1.0))
                    v.synthesize_wav(texto, w, syn_config=cfg)
                except ImportError:  # piper-tts 1.2
                    v.synthesize(texto, w, speaker_id=falante, length_scale=rng.uniform(0.8, 1.3),
                                 noise_scale=rng.uniform(0.5, 0.9), noise_w=rng.uniform(0.6, 1.0))
            return ler_wav(t.name)


def plano_de_vozes(seed: int):
    """Divide as vozes em treino / validação / teste. O teste só tem vozes que o treino nunca ouviu."""
    rng = random.Random(seed)
    var = [v for v in variantes_espeak() if v not in ("whisperf",)]
    rng.shuffle(var)
    n = len(var)
    teste_v, val_v, treino_v = var[: max(2, n // 7)], var[max(2, n // 7): max(4, n // 7 + n // 10)], var[max(4, n // 7 + n // 10):]
    mb = vozes_mbrola()
    teste_mb = [m for m in mb if m == "mb-br4"]
    treino_mb = [m for m in mb if m not in teste_mb]
    return {
        "treino": {"espeak": treino_v, "mbrola": treino_mb},
        "val": {"espeak": val_v, "mbrola": []},
        "teste": {"espeak": teste_v, "mbrola": teste_mb},
    }


def sortear_voz(rng, plano_split, ingles_frac=0.12):
    """Devolve (nome_da_voz_espeak, é_inglês)."""
    if plano_split["mbrola"] and rng.random() < 0.35:
        return rng.choice(plano_split["mbrola"]), False
    var = rng.choice(plano_split["espeak"]) if plano_split["espeak"] else None
    if rng.random() < ingles_frac:
        base = rng.choice(["en-us", "en", "es"])
        return (f"{base}+{var}" if var else base), True
    base = "pt-br" if rng.random() < 0.85 else "pt"
    return (f"{base}+{var}" if var else base), False


def gerar_vozes(args):
    """Gera as falas sem efeito nenhum, separadas por conjunto. Salva em dados/vozes_<split>.pkl."""
    rng = random.Random(args.seed)
    plano = plano_de_vozes(args.seed)
    DADOS.mkdir(parents=True, exist_ok=True)
    (DADOS / "plano_vozes.json").write_text(json.dumps(plano, indent=1, ensure_ascii=False))
    log("vozes espeak treino/val/teste:", len(plano["treino"]["espeak"]), len(plano["val"]["espeak"]),
        len(plano["teste"]["espeak"]), "| mbrola treino:", plano["treino"]["mbrola"], "teste:", plano["teste"]["mbrola"])
    piper = Piper(args.piper) if args.piper else None
    quantos = {
        "treino": dict(pos=args.n_pos, par=args.n_par, fra=args.n_fra, cmd=300),
        "val": dict(pos=max(150, args.n_pos // 8), par=max(200, args.n_par // 8), fra=max(150, args.n_fra // 8), cmd=60),
        "teste": dict(pos=max(300, args.n_pos // 5), par=max(400, args.n_par // 5), fra=max(600, args.n_fra // 3), cmd=100),
    }
    frases_todas = F.FRASES + F.frases_geradas(4000, random.Random(args.seed + 1))
    with tempfile.TemporaryDirectory() as tmp:
        for split, q in quantos.items():
            pv = plano[split]
            out = {"pos": [], "par": [], "fra": [], "cmd": []}

            def falar(texto_pt, texto_en=None):
                if piper and split == "treino" and rng.random() < args.piper_frac:
                    voz = rng.choice(piper.vozes)
                    try:
                        return piper.falar(texto_pt, voz, rng.randrange(voz[2]), rng)
                    except Exception as e:  # uma voz ruim não para tudo
                        log("piper falhou:", e)
                voz, en = sortear_voz(rng, pv)
                txt = texto_en if (en and texto_en) else texto_pt
                return espeak(txt, voz, rng.randint(110, 215), rng.randint(15, 85), tmp)

            for _ in range(q["pos"]):
                ch = rng.choice(F.CHAMADAS)
                x = falar(ch.format(k=rng.choice(F.GRAFIAS)), ch.format(k=rng.choice(F.GRAFIAS_EN)))
                if x is not None:
                    out["pos"].append(aparar(x).astype(np.float32))
            for _ in range(q["par"]):
                w = rng.choice(F.PARECIDAS)
                x = falar(rng.choice(F.PARECIDAS_FRASE).format(w=w))
                if x is not None:
                    out["par"].append(aparar(x).astype(np.float32))
            for _ in range(q["fra"]):
                x = falar(rng.choice(frases_todas))
                if x is not None:
                    out["fra"].append(aparar(x).astype(np.float32))
            for _ in range(q["cmd"]):
                x = falar(rng.choice(F.COMANDOS))
                if x is not None:
                    out["cmd"].append(aparar(x).astype(np.float32))
            with open(DADOS / f"vozes_{split}.pkl", "wb") as fh:
                pickle.dump(out, fh)
            log(f"{split}: " + ", ".join(f"{k}={len(v)}" for k, v in out.items()))


# ============================================================================ aumento de dados
class Aumento:
    """Faz o som de TTS limpo parecer microfone de verdade numa casa."""

    def __init__(self, rng: np.random.Generator, ruidos: list[np.ndarray], n_rirs: int = 120):
        self.rng = rng
        self.ruidos = ruidos
        self.rirs = self._rirs(n_rirs)

    def _rirs(self, n):
        try:
            import pyroomacoustics as pra
        except ImportError:
            log("pyroomacoustics não instalado: sem eco de sala")
            return []
        out = []
        for _ in range(n):
            dim = self.rng.uniform([2.5, 2.5, 2.3], [8, 7, 3.5])
            rt60 = self.rng.uniform(0.15, 0.9)
            try:
                e_abs, max_ord = pra.inverse_sabine(rt60, dim)
                sala = pra.ShoeBox(dim, fs=SR, materials=pra.Material(e_abs), max_order=min(max_ord, 12))
                fonte = self.rng.uniform([0.3] * 3, dim - 0.3)
                mic = self.rng.uniform([0.3] * 3, dim - 0.3)
                sala.add_source(fonte)
                sala.add_microphone(mic)
                sala.compute_rir()
                h = np.asarray(sala.rir[0][0], dtype=np.float32)
                h = h[np.argmax(np.abs(h)) - 20:][: int(SR * 0.8)] if np.argmax(np.abs(h)) > 20 else h[: int(SR * 0.8)]
                out.append(h / (np.abs(h).max() + 1e-9))
            except Exception:
                continue
        return out

    def falante(self, x):
        """Vira "outra pessoa": muda o tamanho do trato vocal (formantes), o tom e a velocidade.
        Reamostrar sobe/desce formantes e tom juntos; o pitch_shift devolve o tom para outro valor
        e o time_stretch acerta a duração. (O "Change gender" do Praat travava em alguns áudios.)"""
        try:
            import librosa
        except ImportError:
            return x
        try:
            fs = float(self.rng.uniform(0.84, 1.20))           # formantes: >1 voz "menor" (criança/mulher)
            tom = float(self.rng.uniform(-5, 5))                # semitons, além do que o formante já mudou
            vel = float(self.rng.uniform(0.85, 1.18))
            y = signal.resample_poly(x, 100, int(round(100 * fs))).astype(np.float32)
            y = librosa.effects.pitch_shift(y, sr=SR, n_steps=tom, res_type="soxr_hq")
            y = librosa.effects.time_stretch(y, rate=vel * len(y) / max(1, len(x)))
            y = np.asarray(y, np.float32)
            return y if np.isfinite(y).all() and np.abs(y).max() > 1e-4 else x
        except Exception:
            return x

    def sala(self, x):
        if not self.rirs or self.rng.random() < 0.25:
            return x
        h = self.rirs[self.rng.integers(len(self.rirs))]
        y = signal.fftconvolve(x, h)[: len(x) + len(h) // 4]
        return y.astype(np.float32)

    def mic(self, x):
        """Resposta do microfone: corta graves/agudos de um jeito diferente a cada vez."""
        if self.rng.random() < 0.6:
            lo = self.rng.uniform(60, 300)
            hi = self.rng.uniform(3400, 7800)
            sos = signal.butter(2, [lo, hi], btype="band", fs=SR, output="sos")
            x = signal.sosfilt(sos, x).astype(np.float32)
        return x

    def ruido(self, n):
        r = self.ruidos[self.rng.integers(len(self.ruidos))]
        if len(r) <= n:
            r = np.tile(r, n // len(r) + 1)
        i = self.rng.integers(0, len(r) - n + 1)
        return r[i: i + n]

    def misturar(self, x, snr=None):
        if self.rng.random() < 0.15 and snr is None:
            return x
        snr = self.rng.uniform(-2, 25) if snr is None else snr
        r = self.ruido(len(x))
        px = (x ** 2).mean() + 1e-9
        pr = (r ** 2).mean() + 1e-9
        return (x + r * np.sqrt(px / (pr * 10 ** (snr / 10)))).astype(np.float32)

    def nivel(self, x):
        """Volume final, como o ganho automático do navegador deixaria (às vezes baixo, às vezes estourando)."""
        y = normalizar(x, float(self.rng.uniform(0.05, 0.95)))
        if self.rng.random() < 0.05:
            y = np.clip(y * 2.5, -1, 1)
        return y


def fazer_ruidos(rng: np.random.Generator, falas: list[np.ndarray], segundos=600) -> list[np.ndarray]:
    """Banco de ruído feito aqui mesmo (nada baixado): chiado, ventilador, zumbido, conversa ao fundo,
    "TV", "música" sintética e cliques."""
    n = SR * 20
    out = []
    for _ in range(max(1, segundos // 20)):
        tipo = rng.integers(7)
        if tipo == 0:  # branco / rosa / marrom
            w = rng.standard_normal(n)
            cor = rng.integers(3)
            if cor:
                f = np.fft.rfftfreq(n, 1 / SR)
                f[0] = 1
                w = np.fft.irfft(np.fft.rfft(w) / f ** (0.5 * cor), n)
            r = w
        elif tipo == 1:  # ventilador / ar-condicionado: ruído grave com ronco
            w = signal.sosfilt(signal.butter(2, rng.uniform(200, 1200), fs=SR, output="sos"), rng.standard_normal(n))
            t = np.arange(n) / SR
            r = w * (1 + 0.3 * np.sin(2 * np.pi * rng.uniform(0.3, 3) * t))
        elif tipo == 2:  # zumbido da rede elétrica
            t = np.arange(n) / SR
            f0 = rng.choice([50, 60])
            r = sum(np.sin(2 * np.pi * f0 * k * t) / k for k in range(1, 8)) + 0.05 * rng.standard_normal(n)
        elif tipo in (3, 4) and falas:  # conversa ao fundo (várias pessoas) ou TV
            r = np.zeros(n, np.float32)
            for _ in range(rng.integers(1, 6) if tipo == 3 else 1):
                pos = 0
                while pos < n:
                    f = falas[rng.integers(len(falas))]
                    f = f[: n - pos]
                    r[pos: pos + len(f)] += f * rng.uniform(0.3, 1)
                    pos += len(f) + rng.integers(0, SR // 2)
            if tipo == 4:  # "TV": banda estreita
                r = signal.sosfilt(signal.butter(2, [300, 3500], btype="band", fs=SR, output="sos"), r)
        elif tipo == 5:  # "música": acordes com notas aleatórias e batida
            t = np.arange(n) / SR
            r = np.zeros(n)
            bpm = rng.uniform(70, 150)
            passo = int(SR * 60 / bpm)
            for i in range(0, n, passo * 2):
                nota = 110 * 2 ** (rng.integers(0, 36) / 12)
                seg = slice(i, min(n, i + passo * 2))
                env = np.exp(-np.arange(seg.stop - seg.start) / (SR * 0.4))
                for m in (1, 1.25, 1.5):
                    r[seg] += np.sin(2 * np.pi * nota * m * t[seg]) * env * 0.3
                r[i: i + 800] += rng.standard_normal(min(800, n - i)) * np.exp(-np.arange(min(800, n - i)) / 150)
        else:  # cliques, louça, passos
            r = 0.02 * rng.standard_normal(n)
            for _ in range(rng.integers(10, 60)):
                i = rng.integers(0, n - 2000)
                r[i: i + 2000] += rng.standard_normal(2000) * np.exp(-np.arange(2000) / rng.uniform(50, 600)) * rng.uniform(0.3, 1)
        r = np.asarray(r, np.float32)
        out.append(r / (np.abs(r).max() + 1e-9))
    return out


# ============================================================================ features (openWakeWord)
class Features:
    """Igual ao que a página faz ao vivo (e ao openWakeWord): o mel é calculado em pedaços de
    1280 amostras (80 ms) + 480 de contexto, um pedaço por vez. Isso importa: o melspectrogram.onnx
    corta o piso em (máximo da entrada - 80 dB), e o máximo é da entrada INTEIRA. Calcular o mel
    de 2 s de uma vez (ou de vários pedaços num lote só) dá números diferentes do ao vivo.
    Aqui o lote passa pelo modelo sem esse corte e o corte é feito por pedaço, em numpy."""

    def __init__(self, threads: int = 0):
        import onnx
        o = ort.SessionOptions()
        if threads:
            o.intra_op_num_threads = threads
        m = onnx.load(str(BASE / "melspectrogram.onnx"))
        corte = next(n for n in m.graph.node if n.op_type == "ReduceMax")   # dB antes do corte
        self._db = corte.input[0]
        m.graph.output.append(onnx.helper.make_tensor_value_info(self._db, onnx.TensorProto.FLOAT, None))
        self.mel = ort.InferenceSession(m.SerializeToString(), o, providers=["CPUExecutionProvider"])
        self.emb = ort.InferenceSession(str(BASE / "embedding_model.onnx"), o, providers=["CPUExecutionProvider"])

    def mel_pedacos(self, ch: np.ndarray) -> np.ndarray:
        """ch: (M, 1760) em -1..1 -> (M, 8, 32), cada linha como se fosse a única (igual ao vivo)."""
        out = []
        for i in range(0, len(ch), 8192):
            x = (ch[i: i + 8192] * 32767).astype(np.float32)   # o openWakeWord trabalha na escala do int16
            db = self.mel.run([self._db], {"input": x})[0]       # (m, 1, 8, 32)
            piso = db.reshape(len(db), -1).max(axis=1) - 80.0
            db = np.maximum(db, piso[:, None, None, None])
            out.append(db[:, 0] / 10 + 2)                        # mesma transformação do openWakeWord
        return np.concatenate(out)

    def melspec(self, x: np.ndarray) -> np.ndarray:
        """x: (lote, 480 + 1280*n) -> (lote, 8*n, 32), pedaço por pedaço."""
        b, L = x.shape
        n = (L - 480) // 1280
        idx = np.arange(n)[:, None] * 1280 + np.arange(1760)[None]
        return self.mel_pedacos(x[:, idx].reshape(b * n, 1760)).reshape(b, n * 8, 32)

    def embeddings(self, mel: np.ndarray, fins: np.ndarray) -> np.ndarray:
        """mel: (lote, quadros, 32) -> (lote, len(fins), 96); cada embedding vê os 76 quadros até `fim`."""
        b = mel.shape[0]
        jan = np.stack([mel[:, f - 76: f] for f in fins], axis=1).reshape(-1, 76, 32, 1).astype(np.float32)
        out = [self.emb.run(None, {"input_1": jan[i: i + 4096]})[0] for i in range(0, len(jan), 4096)]
        return np.concatenate(out).reshape(b, len(fins), 96)

    def janelas(self, x: np.ndarray, lote=256) -> np.ndarray:
        """x: (N, 32000) -> (N, 16, 96): os 16 embeddings que o classificador veria ao vivo
        no fim desses 2 s (25 pedaços de 80 ms)."""
        out = []
        for i in range(0, len(x), lote):
            xb = np.pad(x[i: i + lote], ((0, 0), (480, 0)))
            mel = self.melspec(xb)                                  # (b, 200, 32)
            fins = mel.shape[1] - 8 * np.arange(N_EMB)[::-1]        # 80, 88, ..., 200
            out.append(self.embeddings(mel, fins))
        return np.concatenate(out).astype(np.float16)

    def fluxo(self, x: np.ndarray, bloco_s: int = 60):
        """Áudio longo -> um embedding a cada 80 ms, exatamente como a página faz ao vivo.
        Devolve (emb (n, 96), número do pedaço de 80 ms em que cada um saiu, contando de 1)."""
        x = np.concatenate([np.zeros(480, np.float32), x.astype(np.float32)])
        n_ch = (len(x) - 480) // 1280
        idx = np.arange(n_ch)[:, None] * 1280 + np.arange(1760)[None]
        K = bloco_s * SR // 1280
        mel = np.concatenate([self.mel_pedacos(x[idx[c: c + K]]).reshape(-1, 32) for c in range(0, n_ch, K)])
        fins = np.arange(80, len(mel) + 1, 8)
        emb = np.concatenate([self.embeddings(mel[None], fins[i: i + 4096])[0] for i in range(0, len(fins), 4096)])
        return emb, fins // 8


def colocar(fala: np.ndarray, fim_s: float, fundo: np.ndarray | None = None, depois: np.ndarray | None = None):
    """Monta uma janela de 2 s com a fala terminando `fim_s` antes do fim (o que vem depois entra no espaço)."""
    j = np.zeros(JANELA, np.float32) if fundo is None else fundo.copy()
    fim = JANELA - int(fim_s * SR)
    if fim > JANELA:                     # fim_s negativo: a fala continua depois da janela
        fala = fala[: max(1, len(fala) - (fim - JANELA))]
        fim = JANELA
    ini = fim - len(fala)
    a = max(0, ini)
    j[a:fim] += fala[a - ini:]
    if depois is not None and fim < JANELA:
        gap = int(np.random.default_rng().uniform(0.03, 0.2) * SR)
        d = depois[: max(0, JANELA - fim - gap)]
        j[fim + gap: fim + gap + len(d)] += d
    return j


class _Lote:
    """Junta janelas de áudio e transforma em embeddings aos poucos (não cabe tudo na memória)."""

    def __init__(self, feats):
        self.feats, self.aud, self.lab, self.E, self.y = feats, [], [], [], []

    def append(self, j, lab):
        self.aud.append(j)
        self.lab.append(lab)
        if len(self.aud) >= 1024:
            self.flush()

    def flush(self):
        if self.aud:
            self.E.append(self.feats.janelas(np.stack(self.aud).astype(np.float32)))
            self.y.extend(self.lab)
            self.aud, self.lab = [], []

    def fim(self):
        self.flush()
        return np.concatenate(self.E), np.array(self.y, np.int8)


def montar_janelas(vozes: dict, aum: Aumento, rng: np.random.Generator, copias_pos: int, copias_neg: int, feats):
    """Devolve (embeddings, y). Positivas: "Kora" terminando nos últimos 0,05-0,40 s da janela."""
    lote = _Lote(feats)

    def finalizar(j):
        return aum.nivel(aum.misturar(aum.mic(j)))

    cmds = vozes.get("cmd") or [np.zeros(1600, np.float32)]
    for fala in vozes["pos"]:
        for _ in range(copias_pos):
            f = aum.sala(aum.falante(fala) if rng.random() < 0.7 else fala)
            f = normalizar(f)
            depois = normalizar(cmds[rng.integers(len(cmds))]) * rng.uniform(0.5, 1) if rng.random() < 0.4 else None
            fim = rng.uniform(0.05, 0.40)
            lote.append(finalizar(colocar(f, fim, depois=depois)), 1)
        # negativa difícil: a janela termina no meio do "Kora" (ainda não é para acordar)
        f = normalizar(fala)
        corte = int(len(f) * rng.uniform(0.25, 0.6))
        lote.append(finalizar(colocar(f[:corte], rng.uniform(0, 0.2))), 0)
    for grupo, copias in (("par", copias_neg), ("fra", copias_neg)):
        for fala in vozes[grupo]:
            for _ in range(copias):
                f = normalizar(aum.sala(aum.falante(fala) if rng.random() < 0.6 else fala))
                if grupo == "fra" and len(f) > JANELA:
                    i = rng.integers(0, len(f) - JANELA)
                    j = f[i: i + JANELA].copy()
                else:
                    j = colocar(f, rng.uniform(0, 0.6) if grupo == "par" else rng.uniform(-0.5, 1.0) if len(f) < JANELA else 0)
                lote.append(finalizar(j), 0)
    # só ruído / silêncio
    for _ in range(max(200, len(vozes["pos"]) // 2)):
        j = aum.ruido(JANELA) * rng.uniform(0.001, 1) if rng.random() < 0.9 else np.zeros(JANELA, np.float32)
        lote.append(aum.nivel(aum.mic(j)) if np.abs(j).max() > 0 else j, 0)
    return lote.fim()


def gerar_features(args):
    feats = Features(args.threads)
    for split, (cp, cn) in {"treino": (args.copias_pos, args.copias_neg), "val": (2, 1), "teste": (2, 1)}.items():
        extra = {"treino": "fluxo_neg_treino.npz", "val": "fluxo_neg_val.npz", "teste": "fluxo_pos_teste.npz"}[split]
        pronto = (DADOS / f"feat_{split}.npz").exists() and (DADOS / extra).exists()
        if pronto and not args.refazer:
            log(f"{split}: já calculado (use --refazer para calcular de novo)")
            continue
        with open(DADOS / f"vozes_{split}.pkl", "rb") as fh:
            vozes = pickle.load(fh)
        rng = np.random.default_rng(args.seed + {"treino": 0, "val": 1, "teste": 2}[split])
        ruidos = fazer_ruidos(rng, vozes["fra"], segundos=400 if split == "treino" else 200)
        aum = Aumento(rng, ruidos, n_rirs=150 if split == "treino" else 40)
        if split == "treino" and args.gravacoes:
            juntar_gravacoes(vozes, args.gravacoes, rng)
        if (DADOS / f"feat_{split}.npz").exists() and not args.refazer:
            # o rng segue o mesmo caminho só se as janelas forem montadas de novo; os fluxos usam vozes diferentes
            log(f"{split}: janelas já calculadas")
        else:
            log(f"{split}: montando janelas e calculando embeddings…")
            E, y = montar_janelas(vozes, aum, rng, cp, cn, feats)
            log(f"{split}: {len(E)} janelas ({int(y.sum())} com Kora)")
            np.savez_compressed(DADOS / f"feat_{split}.npz", X=E, y=y)
            del E, y
        if split == "teste":
            # fluxos longos para medir falsos disparos por hora e acerto ao vivo
            fluxos_de_teste(vozes, aum, rng, feats)
        elif not (DADOS / extra).exists() or args.refazer:
            horas = args.horas_neg if split == "treino" else 0.5
            log(f"{split}: {horas} h de fala sem Kora (negativos tirados de 80 em 80 ms)…")
            e, ch, h = fluxo_negativo(vozes, aum, rng, feats, horas)
            np.savez_compressed(DADOS / extra, E=e, ch=ch, horas=h)
        log(f"{split}: ok")
        del vozes, aum, ruidos


def juntar_gravacoes(vozes, pasta, rng):
    """Gravações suas e da família: <pasta>/<pessoa>/kora/*.wav e <pasta>/<pessoa>/outras/*.wav.
    Cada "Kora" gravado conta como várias vozes sintéticas (é o dado mais valioso)."""
    n_pos = n_neg = 0
    for f in sorted(glob.glob(os.path.join(pasta, "*", "kora", "*.wav"))):
        x = aparar(ler_wav(f), -35)
        if 0.2 * SR < len(x) < 1.8 * SR:
            vozes["pos"].extend([x] * 8)
            n_pos += 1
    for f in sorted(glob.glob(os.path.join(pasta, "*", "outras", "*.wav"))):
        x = aparar(ler_wav(f), -35)
        if len(x) > 0.2 * SR:
            vozes["fra" if len(x) > 1.5 * SR else "par"].extend([x] * 4)
            n_neg += 1
    log(f"gravações: {n_pos} 'Kora' e {n_neg} outras falas")


def fluxo_negativo(vozes, aum, rng, feats, horas: float, pedaco_h: float = 0.25):
    """Horas de fala comum, palavras parecidas, comandos e ruído, sem nenhum "Kora", com pausas no meio.
    Devolve os embeddings a cada 80 ms (como ao vivo). Serve para treinar (muitos negativos de uma vez)
    e para medir falsos disparos por hora. Feito em pedaços de 15 min para caber na memória."""
    falas = vozes["fra"] + vozes["par"] + vozes.get("cmd", [])
    es, chs, total_s, base = [], [], 0.0, 0
    while total_s < 3600 * horas - 1:
        alvo = min(pedaco_h * 3600, 3600 * horas - total_s)
        partes, n = [], 0
        while n < SR * alvo:
            f = falas[rng.integers(len(falas))]
            f = normalizar(aum.sala(aum.falante(f)) if rng.random() < 0.5 else f)
            partes.append(f)
            partes.append(np.zeros(int(rng.uniform(0.1, 1.5) * SR), np.float32))
            n += len(f) + len(partes[-1])
        neg = np.concatenate(partes)
        del partes
        neg = np.concatenate([aum.nivel(aum.misturar(aum.mic(neg[i: i + SR * 30]))) for i in range(0, len(neg), SR * 30)])
        e, ch = feats.fluxo(neg)
        es.append(e.astype(np.float16))
        chs.append(ch + base)
        base += (len(neg) // 1280) + 1000          # um vão entre os pedaços (os índices não se misturam)
        total_s += len(neg) / SR
        del neg
    return np.concatenate(es), np.concatenate(chs), total_s / 3600


def fluxos_de_teste(vozes, aum, rng, feats):
    """Fluxo 1: muita fala comum + parecidas, sem nenhum "Kora" (falsos disparos por hora).
    Fluxo 2: "Kora" no meio de pausas, conversa e ruído (acerto ao vivo, com hora de cada Kora)."""
    falas = vozes["fra"] + vozes["par"]
    e, ch, horas = fluxo_negativo(vozes, aum, rng, feats, 1.0)   # 1 hora sem "Kora"
    np.savez_compressed(DADOS / "fluxo_neg_teste.npz", E=e, ch=ch, horas=horas)

    partes, marcas, pos = [], [], 0
    cmds = vozes["cmd"]
    for fala in vozes["pos"]:
        for _ in range(2):
            pre = np.zeros(int(rng.uniform(1.0, 3.0) * SR), np.float32)
            if rng.random() < 0.4:  # alguém falando antes
                o = normalizar(falas[rng.integers(len(falas))]) * rng.uniform(0.3, 1)
                pre = np.concatenate([o, np.zeros(int(rng.uniform(0.2, 1.0) * SR), np.float32)])
            f = normalizar(aum.sala(aum.falante(fala) if rng.random() < 0.7 else fala))
            depois = np.concatenate([np.zeros(int(rng.uniform(0.03, 0.3) * SR), np.float32), normalizar(cmds[rng.integers(len(cmds))])]) \
                if rng.random() < 0.5 else np.zeros(0, np.float32)
            bloco = np.concatenate([pre, f, depois, np.zeros(int(1.5 * SR), np.float32)])
            bloco = aum.nivel(aum.misturar(aum.mic(bloco)))
            marcas.append((pos + len(pre), pos + len(pre) + len(f)))
            partes.append(bloco)
            pos += len(bloco)
    s = np.concatenate(partes)
    e, ch = feats.fluxo(s)
    np.savez_compressed(DADOS / "fluxo_pos_teste.npz", E=e.astype(np.float16), ch=ch, marcas=np.array(marcas))


# ============================================================================ classificador (numpy puro)
class MLP:
    """1536 -> 96 -> 96 -> 1. Pequeno de propósito: cabe em qualquer lugar."""

    def __init__(self, rng, d_in=N_EMB * 96, h=96):
        self.p = {
            "W1": rng.standard_normal((d_in, h)).astype(np.float32) * np.sqrt(2 / d_in), "b1": np.zeros(h, np.float32),
            "W2": rng.standard_normal((h, h)).astype(np.float32) * np.sqrt(2 / h), "b2": np.zeros(h, np.float32),
            "W3": rng.standard_normal((h, 1)).astype(np.float32) * np.sqrt(1 / h), "b3": np.zeros(1, np.float32),
        }
        self.mu = np.zeros(d_in, np.float32)   # normalização da entrada (os embeddings vão de -60 a 80)
        self.sd = np.ones(d_in, np.float32)
        self.m = {k: np.zeros_like(v) for k, v in self.p.items()}
        self.v = {k: np.zeros_like(v) for k, v in self.p.items()}
        self.t = 0

    def forward(self, x, treino=False, drop=0.0, rng=None):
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
        z = (h2 @ p["W3"] + p["b3"])[:, 0]
        return z, (x, h1, h2, m1, m2)

    def prever(self, x, lote=8192):
        x = x.reshape(len(x), -1).astype(np.float32)
        return np.concatenate([1 / (1 + np.exp(-self.forward(x[i: i + lote])[0])) for i in range(0, len(x), lote)])

    def passo(self, x, y, w, lr, drop, rng, l2=1e-4):
        z, (x, h1, h2, m1, m2) = self.forward(x, True, drop, rng)
        pr = 1 / (1 + np.exp(-z))
        loss = float(np.sum(w * (np.logaddexp(0, z) - y * z)) / np.sum(w))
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
            gk = g[k] + (l2 * p[k] if k.startswith("W") else 0)
            self.m[k] = 0.9 * self.m[k] + 0.1 * gk
            self.v[k] = 0.999 * self.v[k] + 0.001 * gk * gk
            mh = self.m[k] / (1 - 0.9 ** self.t)
            vh = self.v[k] / (1 - 0.999 ** self.t)
            p[k] -= (lr * mh / (np.sqrt(vh) + 1e-8)).astype(np.float32)
        return loss

    def exportar(self, caminho):
        """ONNX: entrada "input" (1, 16, 96) -> saída "score" (1, 1). Mesmo formato dos modelos do openWakeWord."""
        import onnx
        from onnx import TensorProto, helper, numpy_helper
        p = dict(self.p)
        # a normalização entra dentro da primeira camada: o ONNX recebe o embedding cru
        p["W1"] = self.p["W1"] / self.sd[:, None]
        p["b1"] = self.p["b1"] - (self.mu / self.sd) @ self.p["W1"]
        nos = [
            helper.make_node("Flatten", ["input"], ["x"], axis=1),
            helper.make_node("Gemm", ["x", "W1", "b1"], ["g1"]), helper.make_node("Relu", ["g1"], ["h1"]),
            helper.make_node("Gemm", ["h1", "W2", "b2"], ["g2"]), helper.make_node("Relu", ["g2"], ["h2"]),
            helper.make_node("Gemm", ["h2", "W3", "b3"], ["z"]), helper.make_node("Sigmoid", ["z"], ["score"]),
        ]
        ini = [numpy_helper.from_array(v.astype(np.float32), k) for k, v in p.items()]
        g = helper.make_graph(nos, "kora", [helper.make_tensor_value_info("input", TensorProto.FLOAT, [None, N_EMB, 96])],
                              [helper.make_tensor_value_info("score", TensorProto.FLOAT, [None, 1])], ini)
        m = helper.make_model(g, opset_imports=[helper.make_opsetid("", 13)], producer_name="kora_ww")
        m.ir_version = 8
        onnx.checker.check_model(m)
        onnx.save(m, str(caminho))


def treinar(args):
    tr = np.load(DADOS / "feat_treino.npz")
    va = np.load(DADOS / "feat_val.npz")
    Xt, yt = tr["X"].reshape(len(tr["X"]), -1).astype(np.float32), tr["y"].astype(np.float32)
    Xv, yv = va["X"].reshape(len(va["X"]), -1).astype(np.float32), va["y"].astype(np.float32)
    def janelas_do_fluxo(E, passo):
        E = E.astype(np.float32)
        J = np.lib.stride_tricks.sliding_window_view(E, (N_EMB, 96))[::passo, 0]
        return J.reshape(len(J), -1)

    if (DADOS / "fluxo_neg_treino.npz").exists():
        Xn = janelas_do_fluxo(np.load(DADOS / "fluxo_neg_treino.npz")["E"], 2)
        Xt = np.concatenate([Xt, Xn])
        yt = np.concatenate([yt, np.zeros(len(Xn), np.float32)])
        del Xn
    vneg = np.load(DADOS / "fluxo_neg_val.npz") if (DADOS / "fluxo_neg_val.npz").exists() else None
    Xvs = janelas_do_fluxo(vneg["E"], 1) if vneg is not None else None
    log(f"treino {len(Xt)} ({int(yt.sum())} Kora) · val {len(Xv)} ({int(yv.sum())} Kora)")
    rng = np.random.default_rng(args.seed)
    net = MLP(rng)
    net.mu, net.sd = Xt.mean(0), Xt.std(0) + 1e-3
    peso_neg = args.peso_neg * yt.sum() / max(1, (1 - yt).sum())
    w = np.where(yt == 1, 1.0, peso_neg).astype(np.float32)
    melhor, melhor_p, sem_melhora = -np.inf, None, 0
    for ep in range(args.epocas):
        lr = args.lr * (0.5 * (1 + np.cos(np.pi * ep / args.epocas)))
        ordem = rng.permutation(len(Xt))
        perdas = []
        for i in range(0, len(ordem), args.lote):
            b = ordem[i: i + args.lote]
            perdas.append(net.passo(Xt[b], yt[b], w[b], lr, args.dropout, rng))
        # hard negatives: depois de umas épocas, negativas que o modelo erra pesam mais
        if ep >= 3 and not args.sem_dificeis:
            pt = net.prever(Xt)
            w = np.where(yt == 1, 1.0, peso_neg * (1 + 4 * (pt > 0.3))).astype(np.float32)
        pv = net.prever(Xv)
        rec = (pv[yv == 1] >= 0.5).mean()
        fa = (pv[yv == 0] >= 0.5).mean()
        if Xvs is not None:   # falsos disparos por hora num fluxo contínuo sem "Kora" (vozes de validação)
            fph = len(detectar(net.prever(Xvs), 0.5, 1)) / float(vneg["horas"])
            nota = rec - fph / 100
        else:
            fph = float("nan")
            nota = rec - 10 * fa
        log(f"época {ep + 1:2d} perda {np.mean(perdas):.4f} · val: acerto {rec:.3f} falso {fa:.4f} · {fph:.0f} falsos/h")
        if nota > melhor:
            melhor, melhor_p, sem_melhora = nota, {k: v.copy() for k, v in net.p.items()}, 0
        else:
            sem_melhora += 1
            if sem_melhora >= 8:
                break
    net.p = melhor_p
    saida = Path(args.saida)
    saida.parent.mkdir(parents=True, exist_ok=True)
    net.exportar(saida)
    # confere que o ONNX dá o mesmo que o numpy
    s = ort.InferenceSession(str(saida))
    a = s.run(None, {"input": va["X"][:64].astype(np.float32)})[0][:, 0]
    b = net.prever(va["X"][:64])
    log(f"exportado {saida} ({saida.stat().st_size // 1024} KB), diferença onnx/numpy {np.abs(a - b).max():.2e}")


# ============================================================================ avaliação
def detectar(scores, limiar, seguidos=1, espera=25):
    """Como a página: dispara quando `seguidos` pedaços de 80 ms passam do limiar
    e fica surda por `espera` pedaços (2 s)."""
    disparos, i, n = [], 0, 0
    while i < len(scores):
        n = n + 1 if scores[i] >= limiar else 0
        if n >= seguidos:
            disparos.append(i)
            i += espera
            n = 0
        else:
            i += 1
    return disparos


def avaliar(args):
    s = ort.InferenceSession(str(args.saida))

    def pontuar(E):
        E = E.astype(np.float32)
        jan = np.lib.stride_tricks.sliding_window_view(E, (N_EMB, 96))[:, 0]
        return np.concatenate([s.run(None, {"input": jan[i: i + 4096]})[0][:, 0] for i in range(0, len(jan), 4096)])

    te = np.load(DADOS / "feat_teste.npz")
    pj = s.run(None, {"input": te["X"].astype(np.float32)})[0][:, 0]
    neg = np.load(DADOS / "fluxo_neg_teste.npz")
    pos = np.load(DADOS / "fluxo_pos_teste.npz")
    sn, sp = pontuar(neg["E"]), pontuar(pos["E"])
    chp = pos["ch"][N_EMB - 1:]
    horas = float(neg["horas"])
    marcas = pos["marcas"]
    res = {"horas_sem_kora": round(horas, 2), "kora_no_fluxo": int(len(marcas)), "limiares": {}}
    for lim, seg in [(l, k) for k in (1, 2) for l in (0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9)]:
        fp = len(detectar(sn, lim, seg)) / horas
        d = detectar(sp, lim, seg)
        t = (chp[d] * 1280 - 480).astype(np.int64)     # amostra em que cada disparo saiu
        acertos = sum(any(a <= x <= b + int(1.0 * SR) for x in t) for a, b in marcas)
        falsos_pos = sum(not any(a <= x <= b + int(1.0 * SR) for a, b in marcas) for x in t)
        y = te["y"]
        res["limiares"][f"{lim} x{seg}"] = {
            "acerto_ao_vivo": round(acertos / len(marcas), 3),
            "falsos_por_hora": round(fp, 2),
            "falsos_no_fluxo_com_kora": int(falsos_pos),
            "janelas_acerto": round(float((pj[y == 1] >= lim).mean()), 3),
            "janelas_falso": round(float((pj[y == 0] >= lim).mean()), 4),
        }
    for wav in args.wavs or []:
        x = ler_wav(wav)
        e, ch = Features().fluxo(np.concatenate([np.zeros(SR, np.float32), x, np.zeros(SR, np.float32)]))
        sc = pontuar(e)
        i = int(np.argmax(sc))
        res.setdefault("arquivos", {})[Path(wav).name] = {"maior_score": round(float(sc.max()), 3),
                                                          "em_s": round(float((ch[N_EMB - 1:][i] * 1280 - 480) / SR - 1), 2)}
    print(json.dumps(res, indent=1, ensure_ascii=False))
    (Path(args.saida).with_suffix(".avaliacao.json")).write_text(json.dumps(res, indent=1, ensure_ascii=False))


def notas(args):
    """Nota do modelo a cada 80 ms para cada --wavs, do jeito que a página calcula ao vivo.
    Grava tests/fixtures/kora-notas.json (o teste em JS confere que o navegador dá o mesmo)."""
    s = ort.InferenceSession(str(args.saida))
    f = Features()
    out = {}
    for wav in args.wavs or []:
        x = ler_wav(wav)
        # 1 s de silêncio antes: ao vivo o modelo já está rodando quando a pessoa fala
        e, ch = f.fluxo(np.concatenate([np.zeros(SR, np.float32), x, np.zeros(SR // 2, np.float32)]))
        jan = np.lib.stride_tricks.sliding_window_view(e.astype(np.float32), (N_EMB, 96))[:, 0]
        sc = s.run(None, {"input": jan})[0][:, 0]
        out[Path(wav).name] = {"primeiro_pedaco": int(ch[N_EMB - 1]), "notas": [round(float(v), 5) for v in sc]}
        log(f"{Path(wav).name}: maior nota {sc.max():.3f}")
    destino = AQUI.parent / "tests" / "fixtures" / "kora-notas.json"
    destino.write_text(json.dumps(out))
    log(f"gravado em {destino}")


# ============================================================================ CLI
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("etapa", choices=["vozes", "features", "treinar", "avaliar", "tudo", "notas"])
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--n-pos", type=int, default=3000, help="falas 'Kora' sintéticas no treino")
    ap.add_argument("--n-par", type=int, default=3000, help="palavras parecidas no treino")
    ap.add_argument("--n-fra", type=int, default=2500, help="frases comuns no treino")
    ap.add_argument("--copias-pos", type=int, default=4, help="versões aumentadas de cada 'Kora'")
    ap.add_argument("--copias-neg", type=int, default=2)
    ap.add_argument("--piper", help="pasta com vozes Piper (.onnx + .onnx.json), opcional")
    ap.add_argument("--piper-frac", type=float, default=0.6, help="fração das falas de treino feitas pelo Piper")
    ap.add_argument("--gravacoes", help="pasta com gravações reais (<pessoa>/kora/*.wav, <pessoa>/outras/*.wav)")
    ap.add_argument("--epocas", type=int, default=40)
    ap.add_argument("--lote", type=int, default=512)
    ap.add_argument("--lr", type=float, default=1e-3)
    ap.add_argument("--dropout", type=float, default=0.3)
    ap.add_argument("--peso-neg", type=float, default=3.0, help="quanto um falso disparo pesa mais que perder um Kora")
    ap.add_argument("--sem-dificeis", action="store_true", help="não reforça as negativas que o modelo erra (decora menos as vozes do treino)")
    ap.add_argument("--threads", type=int, default=0)
    ap.add_argument("--refazer", action="store_true", help="calcula de novo as features que já existem")
    ap.add_argument("--horas-neg", type=float, default=4.0, help="horas de fala sem Kora para negativos de treino")
    ap.add_argument("--saida", default=str(AQUI.parent / "static" / "device" / "models" / "kora.onnx"))
    ap.add_argument("--wavs", nargs="*", help="arquivos extras para testar (ex.: tests/fixtures/*.wav)")
    args = ap.parse_args()
    if shutil.which("espeak-ng") is None and args.etapa in ("vozes", "tudo"):
        raise SystemExit("precisa do espeak-ng (Mac: brew install espeak-ng; Linux: apt install espeak-ng mbrola mbrola-br1 mbrola-br3 mbrola-br4)")
    t0 = time.time()
    if args.etapa in ("vozes", "tudo"):
        gerar_vozes(args)
    if args.etapa in ("features", "tudo"):
        gerar_features(args)
    if args.etapa in ("treinar", "tudo"):
        treinar(args)
    if args.etapa in ("avaliar", "tudo"):
        avaliar(args)
    if args.etapa == "notas":
        notas(args)
        return
    log(f"pronto em {(time.time() - t0) / 60:.1f} min")


if __name__ == "__main__":
    main()
