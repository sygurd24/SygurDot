#!/bin/bash
set -euo pipefail

if [ "$EUID" -eq 0 ]; then
    echo "Error: ejecuta este script con tu usuario normal (sin sudo)." >&2
    exit 1
fi

DOTFILES_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LOCAL_APPS_DIR="$DOTFILES_DIR/local_apps"

log() {
    echo "[INFO] $1"
}

log "Instalando Google Chrome..."
if ! command -v google-chrome >/dev/null 2>&1; then
    ARCH=$(dpkg --print-architecture)
    if [ "$ARCH" != "amd64" ]; then
        echo "Error: Google Chrome oficial solo soporta arquitectura amd64 (detectada: $ARCH)." >&2
        exit 1
    fi
    if ! command -v sudo >/dev/null 2>&1; then
        echo "Error: sudo no encontrado." >&2
        exit 1
    fi
    if ! command -v wget >/dev/null 2>&1; then
        sudo apt update || true
        sudo apt install -y wget ca-certificates
    fi

    TMP_DIR=$(mktemp -d)
    trap 'rm -rf "$TMP_DIR"' EXIT
    chmod 755 "$TMP_DIR"
    DEB_FILE="$TMP_DIR/google-chrome-stable_current_amd64.deb"

    log "Descargando Google Chrome..."
    wget -qO "$DEB_FILE" https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb
    chmod 644 "$DEB_FILE"

    log "Instalando Google Chrome via apt..."
    sudo apt update || echo "Aviso: algún repositorio apt falló al actualizar; continuando..." >&2
    sudo apt install -y "$DEB_FILE"
else
    log "Google Chrome ya está instalado."
fi

log "Creando acceso directo de WhatsApp Web para Rofi..."

mkdir -p "$LOCAL_APPS_DIR"
DESKTOP_FILE="$LOCAL_APPS_DIR/whatsapp-web-chrome.desktop"

# User Agent de Windows 10/11 con Chrome para permitir llamadas en WhatsApp Web
CHROME_RAW=$(google-chrome --version 2>/dev/null || true)
CHROME_VERSION=$(echo "$CHROME_RAW" | grep -oE '[0-9]+' | head -n 1 || true)
if [[ ! "$CHROME_VERSION" =~ ^[0-9]+$ ]]; then
    CHROME_VERSION="131"
fi
WINDOWS_UA="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/$CHROME_VERSION.0.0.0 Safari/537.36"

cat <<EOF > "$DESKTOP_FILE"
[Desktop Entry]
Version=1.0
Name=WhatsApp Web - Chrome
Comment=WhatsApp Web App simulando Windows para Video Llamadas
Exec=google-chrome --app=https://web.whatsapp.com/ --password-store=basic --check-for-update-interval=31536000 --simulate-outdated-no-au="Tue, 31 Dec 2099 23:59:59 GMT" --user-agent="$WINDOWS_UA"
Terminal=false
Type=Application
Icon=whatsapp
Categories=Network;InstantMessaging;
EOF

chmod +x "$DESKTOP_FILE"

mkdir -p "$HOME/.local/share/applications"
ln -snf "$DESKTOP_FILE" "$HOME/.local/share/applications/whatsapp-web-chrome.desktop"

if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$HOME/.local/share/applications/" 2>/dev/null || true
fi

log "¡Configuración de WhatsApp Web completada con éxito!"
log "Ya puedes buscar 'WhatsApp Web - Chrome' en tu menú Rofi."
