#!/usr/bin/env bash
# Roda todos os testes da Kora (Python e JS) com um comando só:
#   tests/rodar.sh            # tudo
#   tests/rodar.sh clima      # só os arquivos com "clima" no nome
# Usa o pytest se estiver instalado; senão roda arquivo por arquivo do mesmo jeito.
# Funciona no bash 3.2 do Mac.
set -u
cd "$(dirname "$0")/.."

PY="${PYTHON:-}"
if [ -z "$PY" ]; then
  if [ -x .venv/bin/python ]; then PY=.venv/bin/python; else PY="$(command -v python3 || command -v python)"; fi
fi
FILTRO="${1:-}"

if [ -z "${KORA_SEM_PYTEST:-}" ] && "$PY" -c "import pytest" 2>/dev/null; then
  if [ -n "$FILTRO" ]; then
    exec "$PY" -m pytest tests -q -k "$FILTRO"
  fi
  exec "$PY" -m pytest tests -q
fi

echo "(sem pytest: rodando arquivo por arquivo)"
FALHAS=""
TOTAL=0
for f in tests/test_*.py tests/*.test.js; do
  [ -f "$f" ] || continue
  case "$f" in *"$FILTRO"*) ;; *) continue ;; esac
  TOTAL=$((TOTAL + 1))
  case "$f" in
    *.js)
      if ! command -v node >/dev/null 2>&1; then echo "pula $f (sem node)"; continue; fi
      CMD="node $f" ;;
    *) CMD="$PY $f" ;;
  esac
  if $CMD >/tmp/kora-teste.$$ 2>&1; then
    echo "ok     $f"
  else
    echo "FALHOU $f"
    tail -40 /tmp/kora-teste.$$
    FALHAS="$FALHAS $f"
  fi
done
rm -f /tmp/kora-teste.$$
if [ -n "$FALHAS" ]; then
  echo "Falharam:$FALHAS"
  exit 1
fi
echo "todos os $TOTAL arquivos passaram"
