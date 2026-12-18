"""pytest roda os mesmos testes de sempre, cada arquivo no seu próprio processo.

Cada tests/test_*.py prepara o ambiente antes de importar o servidor (pasta temporária, chaves
vazias, fuso), e a config da Kora é lida uma vez ao importar. Por isso cada arquivo roda sozinho,
igual a `python tests/test_x.py`, e os tests/*.test.js rodam com o node (se houver).

    python -m pytest tests          # tudo
    python -m pytest tests -k clima # só um
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
LIMITE_S = int(os.getenv("KORA_TESTE_LIMITE", "600"))


class Falhou(Exception):
    pass


class Arquivo(pytest.File):
    def collect(self):
        yield Script.from_parent(self, name=self.path.name)


class Script(pytest.Item):
    def _comando(self) -> list[str]:
        if self.path.suffix == ".js":
            node = shutil.which("node")
            if not node:
                pytest.skip("node não instalado")
            return [node, str(self.path)]
        return [sys.executable, str(self.path)]

    def runtest(self) -> None:
        cmd = self._comando()
        try:
            r = subprocess.run(cmd, cwd=RAIZ, capture_output=True, text=True, timeout=LIMITE_S)
        except subprocess.TimeoutExpired as exc:
            raise Falhou(f"passou de {LIMITE_S} s\n{exc.stdout or ''}{exc.stderr or ''}") from None
        if r.returncode != 0:
            raise Falhou(f"saiu com {r.returncode}\n--- saída ---\n{r.stdout[-6000:]}\n--- erros ---\n{r.stderr[-6000:]}")

    def repr_failure(self, excinfo):
        if isinstance(excinfo.value, Falhou):
            return str(excinfo.value)
        return super().repr_failure(excinfo)

    def reportinfo(self):
        return self.path, 0, f"{self.path.name}"


def pytest_collect_file(parent, file_path: Path):
    nome = file_path.name
    if file_path.parent == Path(__file__).resolve().parent and (
            (nome.startswith("test_") and nome.endswith(".py")) or nome.endswith(".test.js")):
        return Arquivo.from_parent(parent, path=file_path)
    return None
