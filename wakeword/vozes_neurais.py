"""Vozes do treino do "Kora": espeak-ng/MBROLA (já tinha) e as neurais abertas Kokoro e Piper.

As vozes neurais ficam em wakeword/dados/vozes/ (baixe com `python wakeword/baixar_vozes.py`).
Kokoro e Piper vêm do pip (kokoro-onnx e piper-tts), sem Homebrew.

Kokoro: 54 vozes prontas. Aqui cada fala usa uma MISTURA aleatória de 1 a 3 delas (média ponderada
dos vetores de estilo), o que dá um "falante" novo a cada fala, sempre com fonemas do português.
Piper: 9 vozes de várias línguas (uma delas com 904 falantes, a LibriTTS), falando com fonemas do
português (sotaque diferente de propósito).

Quem fica de fora do treino (só no teste, para medir de verdade):
  - Kokoro: as misturas de teste só usam vozes que o treino nunca usa (KOKORO_TESTE)
  - Piper: a voz fr-siwis inteira e os falantes 800 a 903 da LibriTTS
  - validação: falantes 750 a 799 da LibriTTS e misturas Kokoro novas
"""
from __future__ import annotations

import os
import subprocess
import tempfile
import warnings
from pathlib import Path

import numpy as np
from scipy import signal

SR = 16000
AQUI = Path(__file__).resolve().parent
PASTA = AQUI / "dados" / "vozes"

KOKORO_MODELO = "kokoro/kokoro-v1.0.int8.onnx"
KOKORO_VOZES = "kokoro/voices-v1.0.bin"
# nunca entram no treino nem na validação
KOKORO_TESTE = ["pm_santa", "ef_dora", "im_nicola", "bf_emma", "am_michael", "af_sky", "hf_beta", "jm_kumo", "zf_xiaoyi"]
KOKORO_PT_TREINO = ["pf_dora", "pm_alex"]

# voz Piper -> língua dela (no espeak)
PIPER = {
    "pt-br-edresson-low": "pt-br", "en-us-libritts-high": "en-us", "nl-mls_5809-low": "nl", "pl-mls_6892-low": "pl",
    "fr-siwis-low": "fr", "de-thorsten-low": "de", "es-carlfm-x-low": "es",
    "en-gb-southern_english_female-low": "en-gb-x-rp", "ca-upc_ona-x-low": "ca",
}
PIPER_TESTE = ["fr-siwis-low"]
LIBRITTS = "en-us-libritts-high"
LIBRITTS_FALANTES = {"treino": range(0, 750), "val": range(750, 800), "teste": range(800, 904)}


# ============================================================================ o que está disponível
def kokoro_disponivel(pasta: Path = PASTA) -> bool:
    if not ((pasta / KOKORO_MODELO).exists() and (pasta / KOKORO_VOZES).exists()):
        return False
    try:
        import kokoro_onnx  # noqa: F401
        return True
    except ImportError:
        return False


def vozes_kokoro(pasta: Path = PASTA) -> list[str]:
    d = np.load(pasta / KOKORO_VOZES)
    return sorted(d.files)


def piper_disponivel(pasta: Path = PASTA) -> list[str]:
    try:
        import piper  # noqa: F401
    except ImportError:
        return []
    return [v for v in PIPER if (pasta / "piper" / f"voice-{v}" / f"{v}.onnx").exists()]


# ============================================================================ sorteio dos "falantes"
class Plano:
    """Sorteia a voz de cada fala, separando treino / val / teste."""

    def __init__(self, pasta: Path = PASTA):
        self.pasta = pasta
        self.kokoro = vozes_kokoro(pasta) if kokoro_disponivel(pasta) else []
        self.k_treino = [v for v in self.kokoro if v not in KOKORO_TESTE]
        self.k_teste = [v for v in self.kokoro if v in KOKORO_TESTE]
        self.piper = piper_disponivel(pasta)

    def resumo(self) -> dict:
        return {
            "kokoro_treino": self.k_treino, "kokoro_teste": self.k_teste,
            "piper_treino": [v for v in self.piper if v not in PIPER_TESTE],
            "piper_teste": [v for v in self.piper if v in PIPER_TESTE] + ([f"{LIBRITTS} falantes 800-903"] if LIBRITTS in self.piper else []),
            "piper_val": [f"{LIBRITTS} falantes 750-799"] if LIBRITTS in self.piper else [],
        }

    def tem(self, fonte: str, split: str) -> bool:
        if fonte == "kokoro":
            return bool(self.k_teste if split == "teste" else self.k_treino)
        if fonte == "piper":
            return bool(self._piper_split(split))
        return False

    def _piper_split(self, split):
        out = []
        for v in self.piper:
            if v == LIBRITTS:
                out.append(v)
            elif split == "teste" and v in PIPER_TESTE:
                out.append(v)
            elif split == "treino" and v not in PIPER_TESTE:
                out.append(v)
        return out

    def kokoro_voz(self, rng, split: str) -> dict:
        base = self.k_teste if split == "teste" else self.k_treino
        k = rng.choices([1, 2, 3], weights=[0.25, 0.45, 0.30])[0]
        nomes = rng.sample(base, min(k, len(base)))
        if split != "teste" and rng.random() < 0.5:           # sotaque brasileiro mais vezes
            nomes[0] = rng.choice(KOKORO_PT_TREINO)
        pesos = np.random.default_rng(rng.randrange(1 << 30)).dirichlet([1.2] * len(nomes))
        lang = rng.choices(["pt-br", "en-us", "es"], weights=[0.88, 0.07, 0.05])[0]
        return {"vozes": [(n, round(float(p), 4)) for n, p in zip(nomes, pesos)],
                "vel": round(rng.uniform(0.78, 1.32), 3), "lang": lang}

    def piper_voz(self, rng, split: str) -> dict:
        vozes = self._piper_split(split)
        # a LibriTTS tem 904 falantes: sai mais vezes, mas não toma conta
        pesos = [3.0 if v == LIBRITTS else (2.0 if v.startswith("pt-br") else 1.0) for v in vozes]
        if split == "teste":
            pesos = [1.5 if v == LIBRITTS else 1.0 for v in vozes]
        voz = rng.choices(vozes, weights=pesos)[0]
        falante = rng.choice(list(LIBRITTS_FALANTES[split])) if voz == LIBRITTS else None
        lang = "pt-br" if rng.random() < 0.85 else PIPER[voz]
        return {"voz": voz, "falante": falante, "len": round(rng.uniform(0.75, 1.35), 3),
                "noise": round(rng.uniform(0.4, 0.9), 3), "nw": round(rng.uniform(0.5, 1.0), 3), "lang": lang}


# ============================================================================ síntese (roda nos processos de trabalho)
_E: dict = {}


def iniciar(pasta: str | None = None, threads: int = 1):
    _E.clear()
    _E["pasta"] = Path(pasta) if pasta else PASTA
    _E["threads"] = threads
    _E["tmp"] = tempfile.mkdtemp(prefix="kora-vozes-")
    warnings.filterwarnings("ignore")
    import logging
    logging.getLogger("piper").setLevel(logging.ERROR)
    logging.getLogger("piper_tts").setLevel(logging.ERROR)
    logging.getLogger("phonemizer").setLevel(logging.ERROR)


def _sessao(caminho):
    import onnxruntime as ort
    o = ort.SessionOptions()
    o.intra_op_num_threads = _E.get("threads", 1)
    o.inter_op_num_threads = 1
    o.log_severity_level = 3
    return ort.InferenceSession(str(caminho), o, providers=["CPUExecutionProvider"])


def _kokoro():
    if "kokoro" not in _E:
        from kokoro_onnx import Kokoro
        p = _E["pasta"]
        _E["kokoro"] = Kokoro.from_session(_sessao(p / KOKORO_MODELO), str(p / KOKORO_VOZES))
    return _E["kokoro"]


def _piper(nome):
    chave = "piper:" + nome
    if chave not in _E:
        from piper import PiperVoice
        f = _E["pasta"] / "piper" / f"voice-{nome}" / f"{nome}.onnx"
        v = PiperVoice.load(str(f))
        v.session = _sessao(f)          # um fio só por processo (são vários processos em paralelo)
        _E[chave] = v
    return _E[chave]


def _para_16k(x: np.ndarray, sr: int) -> np.ndarray:
    x = np.asarray(x, np.float32).reshape(-1)
    if sr != SR:
        g = np.gcd(sr, SR)
        x = signal.resample_poly(x, SR // g, sr // g).astype(np.float32)
    return x


def falar_espeak(texto, o) -> np.ndarray | None:
    import soundfile as sf
    out = os.path.join(_E.get("tmp") or tempfile.gettempdir(), f"e{os.getpid()}.wav")
    r = subprocess.run(["espeak-ng", "-v", o["voz"], "-s", str(o["vel"]), "-p", str(o["tom"]), "-w", out, texto],
                       capture_output=True)
    if r.returncode or not os.path.exists(out) or os.path.getsize(out) < 1000:
        return None
    x, sr = sf.read(out, dtype="float32", always_2d=True)
    return _para_16k(x.mean(axis=1), sr)


def falar_kokoro(texto, o) -> np.ndarray | None:
    k = _kokoro()
    estilo = sum(p * k.get_voice_style(n) for n, p in o["vozes"]).astype(np.float32)
    a, sr = k.create(texto, voice=estilo, speed=o["vel"], lang=o["lang"])
    return _para_16k(a, sr)


def falar_piper(texto, o) -> np.ndarray | None:
    from piper import SynthesisConfig
    v = _piper(o["voz"])
    v.config.espeak_voice = o["lang"]
    cfg = SynthesisConfig(speaker_id=o["falante"], length_scale=o["len"], noise_scale=o["noise"], noise_w_scale=o["nw"])
    pedacos = list(v.synthesize(texto, syn_config=cfg))
    if not pedacos:
        return None
    return _para_16k(np.concatenate([c.audio_float_array for c in pedacos]), pedacos[0].sample_rate)


FALAR = {"espeak": falar_espeak, "kokoro": falar_kokoro, "piper": falar_piper}


def aparar(x: np.ndarray, limiar_db: float = -40) -> np.ndarray:
    """Tira o silêncio do começo e do fim (pelo nível em janelas de 10 ms)."""
    if len(x) < 320:
        return x
    n = len(x) // 160
    e = np.sqrt((x[: n * 160].reshape(n, 160) ** 2).mean(axis=1) + 1e-12)
    ok = np.where(20 * np.log10(e / e.max() + 1e-12) > limiar_db)[0]
    if not len(ok):
        return x
    a, b = max(0, ok[0] - 2) * 160, min(len(x), (ok[-1] + 3) * 160)
    return x[a:b]


def _uma(fonte, texto, o):
    x = FALAR[fonte](texto, o)
    if x is None or len(x) < 1600 or not np.isfinite(x).all() or np.abs(x).max() < 1e-3:
        return None
    x = aparar(x).astype(np.float32)
    # algumas vozes, com fonemas de outra língua, às vezes saem arrastadas ou com pausas enormes
    if len(x) > SR * (0.16 * len(texto) + 1.2):
        return None
    return x


def sintetizar(job):
    """job = (fonte, texto, opções, depois) -> (áudio 16 kHz em float16, fim do "Kora" ou -1) ou None.
    Com `depois` (um comando), a mesma voz fala "Kora," e logo em seguida o comando: o áudio é os dois
    juntos e `fim` diz onde o "Kora" acaba (para a janela terminar logo depois dele)."""
    fonte, texto, o, depois = job
    try:
        x = _uma(fonte, texto, o)
        if x is None:
            return None
        fim = -1
        if depois:
            y = _uma(fonte, depois, o)
            if y is None:
                return None
            fim = len(x)
            x = np.concatenate([x, np.zeros(int(o.get("pausa", 0.1) * SR), np.float32), y])
    except Exception:  # uma voz ou uma frase ruim não para tudo
        return None
    return x.astype(np.float16), fim
