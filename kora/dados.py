"""Onde a Kora guarda o que é só deste computador: skills ligadas, ajustes, contas conectadas,
lembretes e listas. Fica em .kora/ (fora do git), arquivos legíveis só pelo seu usuário.

KORA_DADOS no ambiente troca a pasta (os testes usam uma pasta temporária).
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any

from . import config

PASTA = Path(os.getenv("KORA_DADOS") or (config.BASE_DIR / ".kora"))
_lock = threading.Lock()


def caminho(nome: str) -> Path:
    return PASTA / nome


def ler(nome: str, padrao: Any) -> Any:
    """O que está guardado, ou `padrao` se o arquivo não existe, está estragado ou não é do tipo
    esperado (uma lista no lugar de um dicionário, por exemplo)."""
    try:
        valor = json.loads(caminho(nome).read_text("utf-8"))
    except (OSError, ValueError):
        return padrao
    if isinstance(padrao, (dict, list)) and not isinstance(valor, type(padrao)):
        return padrao
    return valor


def gravar(nome: str, valor: Any) -> None:
    """Grava inteiro e troca de uma vez (nunca deixa um arquivo pela metade)."""
    with _lock:
        PASTA.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(PASTA, 0o700)
        except OSError:
            pass
        alvo = caminho(nome)
        tmp = alvo.with_suffix(alvo.suffix + ".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(valor, f, ensure_ascii=False, indent=1)
        os.replace(tmp, alvo)


def pasta_privada(pasta: Path) -> Path:
    """Cria a pasta (e as de cima que faltarem) legível só pelo seu usuário (áudios, gravações)."""
    pasta.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        os.chmod(pasta, 0o700)
    except OSError:
        pass
    return pasta
