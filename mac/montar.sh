#!/usr/bin/env bash
# Monta mac/build/Kora.app a partir do código. Precisa do Swift da Apple (uma vez: xcode-select --install).
#   ./mac/montar.sh
# Para montar, instalar em ~/Applications e abrir: ./mac/atualizar.sh (o ./kora.sh já faz isso sozinho).
set -euo pipefail
cd "$(dirname "$0")"
[ "$(uname -s)" = Darwin ] || { echo "O app da Kora só monta no macOS."; exit 1; }
xcode-select -p >/dev/null 2>&1 || { echo "Falta o Swift da Apple. Rode uma vez: xcode-select --install"; exit 1; }

VERSAO="$(./versao.sh)"
echo "Montando o app Kora ($VERSAO)…"
swift build -c release --product Kora
BIN="$(swift build -c release --show-bin-path)/Kora"

APP="build/Kora.app"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp "$BIN" "$APP/Contents/MacOS/Kora"
sed "s/__VERSAO_FONTE__/$VERSAO/" Recursos/Info.plist > "$APP/Contents/Info.plist"
printf 'APPL????' > "$APP/Contents/PkgInfo"

# ícone (o mascote), desenhado por código
TMP="$(mktemp -d)"
if swiftc -O Ferramentas/icone.swift -o "$TMP/icone" 2>"$TMP/erro.txt" \
   && "$TMP/icone" "$TMP/Kora.iconset" >/dev/null \
   && iconutil -c icns "$TMP/Kora.iconset" -o "$APP/Contents/Resources/Kora.icns"; then
  :
else
  echo "Aviso: não consegui desenhar o ícone (o app funciona igual)."
  cat "$TMP/erro.txt" 2>/dev/null | head -5
fi
rm -rf "$TMP"

echo "$VERSAO" > "$APP/Contents/Resources/versao-fonte.txt"
# Assinatura "ad-hoc" (local, sem conta da Apple): o macOS exige alguma assinatura para abrir no Mac com chip M.
codesign --force --sign - --identifier com.kora.mac "$APP"
echo "Pronto: mac/$APP"
