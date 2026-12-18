#!/usr/bin/env bash
# Liga a Kora como uma caixinha: um comando só.
#   ./kora.sh
# Prepara o Python na primeira vez, sobe o servidor, abre o Chrome em tela cheia com som e
# microfone liberados (sem clique) e religa os dois sozinho se algum cair.
# Para desligar: Ctrl+C aqui (o Chrome da Kora fecha junto).
set -u
cd "$(dirname "$0")"
PORTA="${KORA_PORT:-8000}"
URL="http://localhost:$PORTA/"
PERFIL="$HOME/.kora-caixinha-chrome"   # perfil só da Kora: não mexe no seu Chrome normal

# ---- Python e dependências (só refaz quando o requirements.txt muda)
if [ ! -x .venv/bin/python ]; then
  echo "Preparando o Python da Kora (só na primeira vez)…"
  python3 -m venv .venv || { echo "Precisa do python3 instalado."; exit 1; }
fi
REQ_HASH="$(cksum requirements.txt | cut -d' ' -f1)"
if [ "$(cat .venv/.kora-req 2>/dev/null)" != "$REQ_HASH" ]; then
  .venv/bin/pip install -q -r requirements.txt && echo "$REQ_HASH" > .venv/.kora-req
fi
# Para a Kora aprender o "Kora" com o uso (retreino de madrugada). Se falhar, a Kora funciona igual,
# só não retreina; tenta de novo na próxima vez.
APR_HASH="$(cksum wakeword/requirements-aprender.txt | cut -d' ' -f1)"
if [ "$(cat .venv/.kora-aprender 2>/dev/null)" != "$APR_HASH" ]; then
  if .venv/bin/pip install -q -r wakeword/requirements-aprender.txt; then
    echo "$APR_HASH" > .venv/.kora-aprender
  else
    echo "Aviso: não consegui instalar o que o retreino do “Kora” precisa. A Kora funciona, só não aprende sozinha ainda."
  fi
fi
[ -f .env ] || { cp .env.example .env; echo "Criei o .env: preencha suas chaves nele e rode de novo."; exit 1; }

# ---- Chrome
if [ -x "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" ]; then
  CHROME="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
else
  CHROME="$(command -v google-chrome || command -v chromium || command -v chromium-browser || true)"
fi
[ -n "$CHROME" ] || { echo "Não achei o Google Chrome."; exit 1; }

PIDS=""
parar() {
  echo; echo "Desligando a Kora…"
  [ -n "$PIDS" ] && kill $PIDS 2>/dev/null
  pkill -f -- "uvicorn server:app --host 127.0.0.1 --port $PORTA" 2>/dev/null
  pkill -f -- "--user-data-dir=$PERFIL" 2>/dev/null
  exit 0
}
trap parar INT TERM

# ---- servidor: religa sozinho se cair
(
  while true; do
    .venv/bin/python -m uvicorn server:app --host 127.0.0.1 --port "$PORTA"
    echo "O servidor caiu. Religando em 2 segundos…"
    sleep 2
  done
) &
PIDS="$!"

# ---- Chrome em tela cheia: reabre sozinho se fechar
while true; do
  until curl -fs -o /dev/null "${URL}api/health"; do sleep 1; done
  "$CHROME" --user-data-dir="$PERFIL" --kiosk --no-first-run --no-default-browser-check \
    --autoplay-policy=no-user-gesture-required --use-fake-ui-for-media-stream "$URL" >/dev/null 2>&1 &
  CPID=$!
  PIDS="$PIDS $CPID"
  wait "$CPID"
  echo "O Chrome da Kora fechou. Abrindo de novo em 2 segundos (Ctrl+C para desligar)."
  sleep 2
done
