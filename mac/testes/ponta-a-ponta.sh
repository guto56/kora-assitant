#!/usr/bin/env bash
# Teste de ponta a ponta do app do Mac com o servidor da Kora de verdade (roda no GitHub, num Mac).
#   mac/testes/ponta-a-ponta.sh mac/build/Kora.app
# Sobe o servidor numa porta separada com dados temporários, abre o app e confere pelo arquivo de
# estado (KORA_ESTADO_ARQUIVO): código -> vincular pelo site -> pareado -> "Kora, conecta no meu
# computador" -> ilha -> desconecta -> reabre o app (token do Keychain) -> servidor cai e volta ->
# desvincular pelo site -> volta a pedir código.
set -euo pipefail
RAIZ="$(cd "$(dirname "$0")/../.." && pwd)"
ALVO="${1:-$RAIZ/mac/build/Kora.app}"
BIN="$ALVO"; [ -d "$ALVO" ] && BIN="$ALVO/Contents/MacOS/Kora"
PY="${PYTHON:-python3}"
PORTA="${KORA_PORTA_TESTE:-8765}"
BASE="http://127.0.0.1:$PORTA"
TMP="$(mktemp -d)"
LOGS="${KORA_LOGS:-$TMP/logs}"; mkdir -p "$LOGS"
ESTADO="$TMP/estado.json"
export KORA_DADOS="$TMP/dados" KORA_TZ="${KORA_TZ:-America/Cuiaba}"
SPID=""; APID=""

falhou() {
  echo "FALHOU: $*"
  echo "--- estado do app:"; cat "$ESTADO" 2>/dev/null || true; echo
  echo "--- fim do log do app:"; tail -30 "$LOGS/app.log" 2>/dev/null || true
  echo "--- fim do log do servidor:"; tail -30 "$LOGS/servidor.log" 2>/dev/null || true
  exit 1
}
limpar() {
  [ -n "$APID" ] && kill "$APID" 2>/dev/null || true
  [ -n "$SPID" ] && kill "$SPID" 2>/dev/null || true
  for _ in 1 2 3 4 5; do security delete-generic-password -s com.kora.mac.token >/dev/null 2>&1 || break; done
}
trap limpar EXIT

campo() { "$PY" -c 'import json,sys
try: print(json.load(open(sys.argv[1])).get(sys.argv[2], ""))
except Exception: print("")' "$ESTADO" "$1"; }

esperar() {  # esperar <campo> <valor> <segundos> <o que>
  local i
  for ((i = 0; i < $3 * 4; i++)); do
    [ "$(campo "$1")" = "$2" ] && { echo "ok: $4"; return 0; }
    sleep 0.25
  done
  falhou "$4 (esperava $1=$2)"
}

subir_servidor() {
  (cd "$RAIZ" && exec "$PY" -m uvicorn server:app --host 127.0.0.1 --port "$PORTA") >>"$LOGS/servidor.log" 2>&1 &
  SPID=$!
  for _ in $(seq 1 120); do curl -fs -o /dev/null "$BASE/api/health" && return 0; sleep 0.25; done
  falhou "servidor não subiu"
}

abrir_app() {
  rm -f "$ESTADO"
  KORA_SERVIDOR="$BASE" KORA_ESTADO_ARQUIVO="$ESTADO" "$BIN" >>"$LOGS/app.log" 2>&1 &
  APID=$!
}

fechar_app() {
  kill "$APID" 2>/dev/null || true
  wait "$APID" 2>/dev/null || true
  APID=""
}

falar() {  # o que o site manda quando a pessoa fala com a Kora
  curl -fs -X POST "$BASE/api/kora" -H 'Content-Type: application/json' \
    -d "{\"text\": \"$1\", \"tts\": \"browser\"}" | tee -a "$LOGS/falas.log" >/dev/null
  echo >>"$LOGS/falas.log"
}

[ -x "$BIN" ] || falhou "não achei o app em $BIN"
for _ in 1 2 3 4 5; do security delete-generic-password -s com.kora.mac.token >/dev/null 2>&1 || break; done

subir_servidor
echo "ok: servidor da Kora em $BASE"

abrir_app
esperar estado codigo 40 "app abriu e mostrou um código"
CODIGO="$(campo codigo)"
[[ "$CODIGO" =~ ^[0-9]{6}$ ]] || falhou "código estranho: $CODIGO"

# código errado não vincula
curl -s -o /dev/null -w '%{http_code}' -X POST "$BASE/api/computador/vincular" -H 'Content-Type: application/json' \
  -d '{"codigo": "000000"}' | grep -q 400 || falhou "código errado foi aceito"

# o código certo, como se fosse digitado nos Ajustes do site
curl -fs -X POST "$BASE/api/computador/vincular" -H 'Content-Type: application/json' \
  -d "{\"codigo\": \"$CODIGO\"}" >/dev/null || falhou "vincular pelo site"
esperar estado pareado 15 "pareou pelo código"
COFRE="$(campo cofre)"
echo "info: token guardado em: $COFRE"

falar "Kora, conecta no meu computador"
esperar estado sessao 10 "voz: Kora conectou no computador (mascote aceso)"
esperar ilha True 5 "ilha 'Kora conectada' apareceu"
sleep 1.2
screencapture -x "$LOGS/kora-conectada.png" 2>/dev/null || echo "info: sem permissão para foto da tela (normal no GitHub)"

falar "Kora, desconecta"
esperar estado pareado 10 "voz: Kora desconectou"

# reabre o app: tem que voltar pareado sozinho, com o token guardado
fechar_app
abrir_app
if [ "$COFRE" = keychain ]; then
  esperar estado pareado 25 "reabriu o app e reconectou com o token do Keychain, sem código"
else
  echo "aviso: o Keychain recusou neste Mac de teste; o token ficou só na memória. Pulando a reabertura."
  esperar estado codigo 25 "reabriu o app"
  curl -fs -X POST "$BASE/api/computador/vincular" -H 'Content-Type: application/json' \
    -d "{\"codigo\": \"$(campo codigo)\"}" >/dev/null || falhou "vincular de novo"
  esperar estado pareado 15 "pareou de novo"
fi

# liga pelo site (botão "Conectar agora")
curl -fs -X POST "$BASE/api/computador/sessao" -H 'Content-Type: application/json' -d '{"ativa": true}' >/dev/null \
  || falhou "conectar pelo site"
esperar estado sessao 10 "site: Conectar agora"

# servidor cai e volta: o app percebe e reconecta sozinho
kill "$SPID"; wait "$SPID" 2>/dev/null || true; SPID=""
esperar estado sem_servidor 20 "app percebeu que a Kora desligou"
subir_servidor
esperar estado pareado 30 "app reconectou sozinho quando a Kora voltou"

# desvincular pelo site: o app volta a mostrar código
APARELHO="$(curl -fs "$BASE/api/computador" | "$PY" -c 'import json,sys; print([a for a in json.load(sys.stdin)["aparelhos"] if a["online"]][0]["id"])')"
curl -fs -X DELETE "$BASE/api/computador/$APARELHO" >/dev/null || falhou "desvincular pelo site"
esperar estado codigo 25 "desvinculado pelo site, app voltou a mostrar código"

fechar_app
echo "TUDO CERTO: app do Mac + servidor da Kora de ponta a ponta."
