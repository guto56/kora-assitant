#!/usr/bin/env bash
# Deixa o app Kora do Mac na última versão e aberto. O ./kora.sh chama sozinho a cada vez que liga.
#   - Se o app instalado já é desta versão do código: só abre (se estiver fechado).
#   - Se mudou: monta com o Swift da Apple (mac/montar.sh), troca o app instalado e abre.
#   - Sem Swift: tenta baixar o app pronto do GitHub (último build "App do Mac" que passou), com o gh.
# Variáveis: KORA_MAC_DESTINO (padrão ~/Applications), KORA_MAC_ABRIR=0 (não abre), KORA_PORT.
set -uo pipefail
cd "$(dirname "$0")"
[ "$(uname -s)" = Darwin ] || exit 0

DESTINO="${KORA_MAC_DESTINO:-$HOME/Applications}"
APP="$DESTINO/Kora.app"
ABRIR="${KORA_MAC_ABRIR:-1}"
QUERO="$(./versao.sh)"
TEM="$(cat "$APP/Contents/Resources/versao-fonte.txt" 2>/dev/null || true)"

rodando() { pgrep -x Kora >/dev/null 2>&1; }

abrir() {
  [ "$ABRIR" = 1 ] || return 0
  # Kora em outra porta: o app precisa saber (só se a pessoa não escolheu um endereço no menu)
  if [ -n "${KORA_PORT:-}" ] && [ "${KORA_PORT}" != 8000 ] && ! defaults read com.kora.mac servidor >/dev/null 2>&1; then
    defaults write com.kora.mac servidor "http://localhost:${KORA_PORT}"
  fi
  if rodando; then
    echo "App do Mac já está aberto."
  else
    open -g "$APP" && echo "Abri o app da Kora (ícone na barra de cima)."
  fi
}

instalar() {
  local origem="$1" versao="$2"
  mkdir -p "$DESTINO"
  if rodando; then
    pkill -x Kora 2>/dev/null
    for _ in 1 2 3 4 5 6 7 8 9 10; do rodando || break; sleep 0.3; done
  fi
  rm -rf "$APP"
  ditto "$origem" "$APP"
  xattr -dr com.apple.quarantine "$APP" 2>/dev/null || true
  echo "App do Mac atualizado ($versao) em $APP"
}

if [ "$TEM" = "$QUERO" ] && [ -x "$APP/Contents/MacOS/Kora" ]; then
  echo "App do Mac em dia ($QUERO)."
  abrir
  exit 0
fi

if xcode-select -p >/dev/null 2>&1 && xcrun --find swift >/dev/null 2>&1; then
  if ./montar.sh; then
    instalar "build/Kora.app" "$QUERO"
    abrir
    exit 0
  fi
  echo "Não consegui montar o app do Mac agora. A Kora funciona igual; tento de novo na próxima vez."
fi

# Sem Swift (ou a montagem falhou): baixa o app pronto do GitHub, se o gh estiver instalado e logado.
if command -v gh >/dev/null 2>&1 && gh auth status >/dev/null 2>&1; then
  RUN="$(gh run list --workflow mac.yml --branch main --status success --limit 1 --json databaseId -q '.[0].databaseId' 2>/dev/null || true)"
  if [ -n "$RUN" ]; then
    TMP="$(mktemp -d)"
    if gh run download "$RUN" -n Kora-mac -D "$TMP" >/dev/null 2>&1 && [ -f "$TMP/Kora-mac.zip" ] \
       && ditto -x -k "$TMP/Kora-mac.zip" "$TMP/app" && [ -d "$TMP/app/Kora.app" ]; then
      BAIXADA="$(cat "$TMP/app/Kora.app/Contents/Resources/versao-fonte.txt" 2>/dev/null || echo '?')"
      if [ "$BAIXADA" != "$TEM" ] || [ ! -d "$APP" ]; then
        instalar "$TMP/app/Kora.app" "$BAIXADA (baixado do GitHub)"
      fi
      rm -rf "$TMP"
      abrir
      exit 0
    fi
    rm -rf "$TMP"
  fi
fi

if [ -d "$APP" ]; then
  echo "Não consegui atualizar o app do Mac; abrindo a versão que já está instalada."
  abrir
else
  echo "Para o app da Kora no Mac: rode uma vez  xcode-select --install  e depois ./kora.sh de novo."
fi
exit 0
