#!/usr/bin/env bash
# Impressão do código-fonte do app (12 caracteres). Muda quando qualquer arquivo do app muda;
# o ./kora.sh compara com a do app instalado para saber se precisa montar de novo.
set -euo pipefail
cd "$(dirname "$0")"
if command -v shasum >/dev/null 2>&1; then sha() { shasum -a 256; } else sha() { sha256sum; }; fi
find Package.swift Sources Recursos Ferramentas -type f ! -name '.DS_Store' | LC_ALL=C sort | while read -r f; do
  printf '%s\n' "$f"
  sha < "$f"
done | sha | cut -c1-12
