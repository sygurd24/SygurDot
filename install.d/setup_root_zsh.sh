#!/bin/bash
# setup_root_zsh.sh - Configure Powerlevel10k for root user safely and idempotently.

set -euo pipefail

SUDO=""
if [ "$EUID" -ne 0 ]; then
    if ! command -v sudo >/dev/null 2>&1; then
        echo "[ERROR] sudo not found. Run as root or install sudo." >&2
        exit 1
    fi
    SUDO="sudo"
fi

# Resolve source user home even when invoked under sudo -H / root
SRC_USER="${SUDO_USER:-$(id -un)}"
SRC_HOME="$(getent passwd "$SRC_USER" | cut -d: -f6 || true)"
if [ -z "$SRC_HOME" ] || [ "$SRC_HOME" = "/root" ]; then
    echo "[WARN] Could not resolve a non-root source home for root Zsh setup. Skipping." >&2
    exit 0
fi

ZSH_BIN="$(command -v zsh || true)"
if [ -z "$ZSH_BIN" ] || [ ! -x "$ZSH_BIN" ]; then
    echo "[WARN] zsh is not installed yet. Skipping root Zsh setup." >&2
    exit 0
fi

if [ ! -f "$SRC_HOME/.zshrc" ] || [ ! -f "$SRC_HOME/.p10k.zsh" ]; then
    echo "[WARN] Missing $SRC_HOME/.zshrc or $SRC_HOME/.p10k.zsh. Skipping root Zsh setup." >&2
    exit 0
fi

echo "[INFO] Changing root shell to $ZSH_BIN..."
$SUDO chsh -s "$ZSH_BIN" root

echo "[INFO] Copying Zsh configuration and plugins to /root..."
$SUDO install -d -o root -g root -m 755 /root/.zsh
if [ -d "$SRC_HOME/.zsh" ]; then
    $SUDO cp -a "$SRC_HOME/.zsh/." /root/.zsh/ 2>/dev/null || true
fi
$SUDO cp -L --remove-destination "$SRC_HOME/.zshrc" /root/.zshrc
$SUDO cp -L --remove-destination "$SRC_HOME/.p10k.zsh" /root/.p10k.zsh

if ! $SUDO grep -q "# Root user customizations (Added by setup_root_zsh.sh)" /root/.p10k.zsh; then
    echo "[INFO] Personalizing root prompt..."
    $SUDO tee -a /root/.p10k.zsh >/dev/null <<'EOF'

# Root user customizations (Added by setup_root_zsh.sh)
typeset -g POWERLEVEL9K_CONTEXT_ROOT_TEMPLATE='ROOT'
typeset -g POWERLEVEL9K_CONTEXT_ROOT_VISUAL_IDENTIFIER_EXPANSION=''
typeset -g POWERLEVEL9K_CONTEXT_ROOT_FOREGROUND=1
typeset -g POWERLEVEL9K_CONTEXT_{DEFAULT,SUDO}_{CONTENT,VISUAL_IDENTIFIER}_EXPANSION=
EOF
fi

$SUDO chown -R root:root /root/.zsh /root/.zshrc /root/.p10k.zsh

echo "[SUCCESS] root user is now configured with Powerlevel10k."
