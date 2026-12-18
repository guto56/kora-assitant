#!/usr/bin/env bash
# Liga a Kora como uma caixinha: um comando só.
#   ./kora.sh
# Prepara o Python na primeira vez, sobe o servidor, abre o Chrome em tela cheia com som e
# microfone liberados (sem clique) e religa os dois sozinho se algum cair.
# Para desligar: Ctrl+C aqui (o Chrome da Kora fecha junto).
set -u
cd "$(dirname "$0")"
PORTA="${KORA_PORT:-8000}"
# Só este computador ouve a Kora. Para a caixinha de verdade em outro aparelho da rede, use
# KORA_HOST=0.0.0.0 e ponha o endereço dela em KORA_HOSTS no .env (veja "Segurança" no README).
HOST="${KORA_HOST:-127.0.0.1}"
URL="http://localhost:$PORTA/"
PERFIL="$HOME/.kora-caixinha-chrome"   # perfil só da Kora: não mexe no seu Chrome normal

# ---- Python e dependências (só refaz quando o requirements.txt muda)
if [ ! -x .venv/bin/python ]; then
  echo "Preparando o Python da Kora (só na primeira vez)…"
  python3 -m venv .venv || { echo "Precisa do python3 instalado."; exit 1; }
fi
# Se a instalação falhar (sem internet, por exemplo), tenta de novo antes de cada religada.
garantir_requisitos() {
  local h
  h="$(cksum requirements.txt | cut -d' ' -f1)"
  [ "$(cat .venv/.kora-req 2>/dev/null)" = "$h" ] && return 0
  if .venv/bin/pip install -q -r requirements.txt; then
    echo "$h" > .venv/.kora-req
  else
    echo "Não consegui instalar as peças da Kora agora (a internet caiu?). Tento de novo já já."
    return 1
  fi
}
garantir_requisitos
# Para a Kora aprender o "Kora" com o uso (retreino de madrugada) ela precisa do numpy no .venv.
# Confere toda vez que liga (e antes de religar o servidor), não só quando o arquivo muda: se uma
# instalação antiga falhou no meio, esta refaz sozinha. Se falhar, a Kora funciona igual, só não
# retreina; o servidor tenta treinar de novo sozinho quando a peça aparecer.
garantir_aprender() {
  local h
  h="$(cksum wakeword/requirements-aprender.txt | cut -d' ' -f1)"
  if [ "$(cat .venv/.kora-aprender 2>/dev/null)" = "$h" ] && .venv/bin/python -c "import numpy" 2>/dev/null; then
    return 0
  fi
  echo "Preparando o aprendizado do “Kora”…"
  if .venv/bin/python -m pip install -q --disable-pip-version-check -r wakeword/requirements-aprender.txt && .venv/bin/python -c "import numpy" 2>/dev/null; then
    echo "$h" > .venv/.kora-aprender
  else
    rm -f .venv/.kora-aprender
    echo "Aviso: não consegui preparar o aprendizado do “Kora” agora (sem internet?). A Kora funciona igual e eu tento de novo na próxima vez."
  fi
}
garantir_aprender
[ -f .env ] || { cp .env.example .env; echo "Criei o .env: preencha suas chaves nele e rode de novo."; exit 1; }

# ---- App da Kora no Mac (o mascote na barra de cima): quando o código do app muda (git pull),
# monta de novo, instala em ~/Applications e abre; se já está em dia, só abre. Roda em paralelo,
# a Kora não espera. Para desligar: KORA_MAC_APP=off (aqui ou no .env).
MAC_APP="${KORA_MAC_APP:-$(grep -E '^KORA_MAC_APP=' .env 2>/dev/null | tail -1 | cut -d= -f2- | tr -d '"\047 \r')}"
if [ "$(uname -s)" = Darwin ] && [ "$MAC_APP" != off ] && [ -x mac/atualizar.sh ]; then
  if [ "${KORA_SO_APP:-0}" = 1 ]; then   # só o app (usado no teste do GitHub)
    KORA_PORT="$PORTA" mac/atualizar.sh
    exit $?
  fi
  ( KORA_PORT="$PORTA" mac/atualizar.sh 2>&1 | while IFS= read -r l; do echo "[app do Mac] $l"; done ) &
fi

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
  pkill -f -- "uvicorn server:app --host $HOST --port $PORTA" 2>/dev/null
  pkill -f -- "--user-data-dir=$PERFIL" 2>/dev/null
  exit 0
}
trap parar INT TERM

# ---- servidor: religa sozinho se cair
(
  while true; do
    garantir_requisitos
    garantir_aprender
    inicio=$SECONDS
    .venv/bin/python -m uvicorn server:app --host "$HOST" --port "$PORTA"
    if [ $((SECONDS - inicio)) -lt 10 ]; then
      # caiu logo ao ligar: espera mais, para não ficar religando sem parar
      echo "O servidor não conseguiu ligar. Tento de novo em 15 segundos…"
      sleep 15
    else
      echo "O servidor caiu. Religando em 2 segundos…"
      sleep 2
    fi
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
