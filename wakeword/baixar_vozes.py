#!/usr/bin/env python3
"""Baixa as vozes neurais abertas usadas no treino do "Kora" para wakeword/dados/vozes/ (fora do git).

  python wakeword/baixar_vozes.py            # baixa o que falta e confere tamanho e hash
  python wakeword/baixar_vozes.py --conferir # só confere o que já está lá

Tudo vem de downloads públicos do GitHub, sem conta e sem cadastro:
  - Kokoro (modelo e vozes, Apache-2.0), dos arquivos do projeto kokoro-onnx
  - vozes do Piper (licença de cada uma no MODEL_CARD que vem junto; veja wakeword/LICENCAS-VOZES.md)

São ~800 MB. Só o treino precisa disso; a caixinha não usa nada daqui.
Precisa só da biblioteca padrão do Python.
"""
from __future__ import annotations

import argparse
import hashlib
import shutil
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

AQUI = Path(__file__).resolve().parent
DESTINO = AQUI / "dados" / "vozes"

KOKORO = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
PIPER = "https://github.com/rhasspy/piper/releases/download/v0.0.2/"

# nome, url, tamanho em bytes, sha256, licença (do MODEL_CARD / repositório)
ARQUIVOS = [
    ("kokoro/kokoro-v1.0.int8.onnx", KOKORO + "kokoro-v1.0.int8.onnx", 92361271,
     "6e742170d309016e5891a994e1ce1559c702a2ccd0075e67ef7157974f6406cb", "Apache-2.0"),
    ("kokoro/voices-v1.0.bin", KOKORO + "voices-v1.0.bin", 28214398,
     "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d", "Apache-2.0"),
]
# As vozes MLS de espanhol e francês (es-mls_10246, es-mls_9972, fr-mls_1840) ficaram de fora: com
# fonemas do português elas falam arrastado, com pausas longas no meio (duas a três vezes mais lentas).
VOZES_PIPER = [
    # (voz, tamanho do .tar.gz, sha256, licença dos dados)
    ("pt-br-edresson-low", 58258517, "c68be522a526e77f49e90eeb4c13c01b4acdfeb635759f0eeb0eea8f16fd1f33", "CC BY 4.0"),
    ("en-us-libritts-high", 120620366, "328e3e9cb573a43a6c5e1aeca386e971232bdb1418a74d4674cf726c973a0ea8", "CC BY 4.0"),
    ("nl-mls_5809-low", 58252731, "398b9f0318dfe9d613cb066444efec0d8491905ae34cf502edb52030b75ef51c", "CC BY 4.0"),
    ("pl-mls_6892-low", 58251456, "5361fcf586b1285025a2ccb8b7500e07c9d66fa8126ef518709c0055c4c0d6f4", "CC BY 4.0"),
    ("fr-siwis-low", 18828809, "d3db8d47053e9b4108e1c1d29d5ea2b5b1a152183616c3134c222110ccde20f2", "CC BY 4.0"),
    ("de-thorsten-low", 58260329, "4d052a7726b77719d0dbc66c845f1d0fe4432bfbd26f878f6dd0883d49e9e43d", "CC0"),
    ("es-carlfm-x-low", 18825198, "0156a186de321639e6295521f667758ad086bc8433f0a6797a9f044ed5cf5bf3", "domínio público"),
    ("en-gb-southern_english_female-low", 58255770,
     "7c1bbe23e61a57bdb450b137f69a83ff5358159262e1ed7d2308fa14f4924da9", "CC BY-SA 4.0"),
    ("ca-upc_ona-x-low", 18716208, "c750d3f6ad35c8d95d5b0d1ad30ede2525524e48390f70a0871bdb7980cc271e", "CC BY-SA 3.0 ES"),
]
for _v, _t, _h, _l in VOZES_PIPER:
    ARQUIVOS.append((f"piper/voice-{_v}.tar.gz", f"{PIPER}voice-{_v}.tar.gz", _t, _h, _l))


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for bloco in iter(lambda: f.read(1 << 20), b""):
            h.update(bloco)
    return h.hexdigest()


def confere(p: Path, tamanho: int, hash_: str) -> bool:
    return p.exists() and p.stat().st_size == tamanho and sha256(p) == hash_


def baixar(url: str, destino: Path, tamanho: int) -> None:
    destino.parent.mkdir(parents=True, exist_ok=True)
    tmp = destino.with_suffix(destino.suffix + ".parcial")
    req = urllib.request.Request(url, headers={"User-Agent": "kora-wakeword"})
    with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
        feito = 0
        while True:
            b = r.read(1 << 20)
            if not b:
                break
            f.write(b)
            feito += len(b)
            if sys.stdout.isatty():
                print(f"\r  {destino.name}: {feito / 1e6:6.1f} de {tamanho / 1e6:.1f} MB", end="", flush=True)
    if sys.stdout.isatty():
        print()
    tmp.replace(destino)


def extrair_piper(tgz: Path) -> Path:
    """Abre o .tar.gz numa pasta própria (só os arquivos esperados, sem caminhos estranhos)."""
    pasta = tgz.parent / tgz.name.replace(".tar.gz", "")
    nome = pasta.name.replace("voice-", "")
    esperados = {f"{nome}.onnx", f"{nome}.onnx.json", "MODEL_CARD"}
    if all((pasta / e).exists() for e in esperados):
        return pasta
    pasta.mkdir(exist_ok=True)
    with tarfile.open(tgz) as t:
        for m in t.getmembers():
            base = Path(m.name).name
            if m.isfile() and base in esperados:
                with t.extractfile(m) as src, open(pasta / base, "wb") as dst:
                    shutil.copyfileobj(src, dst)
    return pasta


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--conferir", action="store_true", help="só confere, não baixa")
    ap.add_argument("--destino", default=str(DESTINO))
    args = ap.parse_args()
    dest = Path(args.destino)
    ruins = 0
    for nome, url, tamanho, hash_, lic in ARQUIVOS:
        p = dest / nome
        if confere(p, tamanho, hash_):
            print(f"ok      {nome} ({lic})")
        elif args.conferir:
            print(f"FALTA   {nome}")
            ruins += 1
            continue
        else:
            print(f"baixando {nome} ({lic})")
            try:
                baixar(url, p, tamanho)
            except Exception as e:  # rede fora, link mudou…
                print(f"  não deu para baixar: {e}")
                ruins += 1
                continue
            if not confere(p, tamanho, hash_):
                print(f"  arquivo diferente do esperado (tamanho ou hash): apagado")
                p.unlink(missing_ok=True)
                ruins += 1
                continue
        if nome.endswith(".tar.gz"):
            extrair_piper(p)
    print("tudo certo" if not ruins else f"{ruins} arquivo(s) com problema")
    return 1 if ruins else 0


if __name__ == "__main__":
    sys.exit(main())
