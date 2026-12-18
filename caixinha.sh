#!/usr/bin/env bash
# Abre a Kora como caixinha: Chrome em tela cheia, som e microfone liberados sem clique,
# e reabre sozinho se o Chrome fechar ou o servidor cair. Rode com o servidor já ligado
# (uvicorn server:app --port 8000) ou deixe este script esperando ele subir.
# Para sair: Ctrl+C neste terminal e depois Cmd+Q no Chrome.
URL="${KORA_URL:-http://localhost:8000/}"
PERFIL="$HOME/.kora-caixinha-chrome"   # perfil só da Kora: não mexe no seu Chrome normal

if [ -x "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" ]; then
  CHROME="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
else
  CHROME="$(command -v google-chrome || command -v chromium || command -v chromium-browser)"
fi
[ -n "$CHROME" ] || { echo "Não achei o Chrome."; exit 1; }

while true; do
  until curl -fs -o /dev/null "${URL%/}/api/health"; do echo "Esperando o servidor em $URL…"; sleep 2; done
  "$CHROME" --user-data-dir="$PERFIL" --kiosk --no-first-run --no-default-browser-check \
    --autoplay-policy=no-user-gesture-required --use-fake-ui-for-media-stream "$URL"
  echo "O Chrome fechou. Abrindo de novo em 2 segundos (Ctrl+C para parar)."
  sleep 2
done
