#!/bin/bash
set -euo pipefail

if [ "$EUID" -ne 0 ]; then
    echo "Este script necesita permisos de root. Ejecuta:"
    echo "  sudo $0 $*"
    exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OPT_DIR="/opt/face-auth"
DATA_DIR="/var/lib/face-auth"
USERS_DIR="$DATA_DIR/users"
PAM_OUT="/usr/lib/x86_64-linux-gnu/security/pam_face_auth.so"
MODELS_URL="https://github.com/deepinsight/insightface/releases/download/v0.7/buffalo_sc.zip"

LIGHTDM_PAM="/etc/pam.d/lightdm"
LIGHTDM_PAM_BAK="/etc/pam.d/lightdm.bak"
LIGHTDM_CONFD_FILE="/etc/lightdm/lightdm.conf.d/60-face-auth.conf"

configure_lightdm_pam() {
    if [ ! -f "$LIGHTDM_PAM" ]; then
        return 0
    fi
    if [ ! -f "$PAM_OUT" ]; then
        echo "Aviso: $PAM_OUT no está instalado; omitiendo configuración de LightDM." >&2
        return 0
    fi

    # Create a clean one-time backup of stock /etc/pam.d/lightdm before modifying
    if [ ! -f "$LIGHTDM_PAM_BAK" ] && ! grep -q "pam_face_auth.so" "$LIGHTDM_PAM"; then
        cp -p "$LIGHTDM_PAM" "$LIGHTDM_PAM_BAK"
    fi

    local tmp_pam
    tmp_pam=$(mktemp /etc/pam.d/.lightdm.face-auth.XXXXXX)
    chmod 644 "$tmp_pam"

    if ! python3 - "$LIGHTDM_PAM" "$tmp_pam" <<'PYEOF'
import re
import sys
from pathlib import Path

src_path = Path(sys.argv[1])
dst_path = Path(sys.argv[2])
text = src_path.read_text(encoding="utf-8")

managed_block = """# BEGIN face-auth
# Hardened local IR facial login (auto-scan on greeter + empty-Enter retry + TPM2 keyring handoff)
# - Enrolled users: auto-scans on greeter load; falls back to password if no match.
# - Unenrolled users: skipped in <0.2ms without activating the IR camera.
-auth [success=3 default=ignore] pam_face_auth.so auto unlock_keyring
auth [success=2 default=ignore] pam_unix.so nullok
-auth [success=1 default=ignore] pam_face_auth.so empty_retry unlock_keyring
auth requisite pam_deny.so
auth required pam_permit.so
# END face-auth"""

block_re = re.compile(r"# BEGIN face-auth\n.*?# END face-auth", re.DOTALL)
include_re = re.compile(r"^@include[ \t]+common-auth[ \t]*$", re.MULTILINE)

if block_re.search(text):
    new_text = block_re.sub(managed_block, text, count=1)
elif include_re.search(text):
    new_text = include_re.sub(managed_block, text, count=1)
else:
    sys.stderr.write(
        "Error: no se encontró '@include common-auth' ni bloque '# BEGIN face-auth' en /etc/pam.d/lightdm.\n"
    )
    sys.exit(1)

dst_path.write_text(new_text, encoding="utf-8")
PYEOF
    then
        rm -f "$tmp_pam"
        return 1
    fi

    chown root:root "$tmp_pam"
    chmod 644 "$tmp_pam"
    mv -f "$tmp_pam" "$LIGHTDM_PAM"

    # Override Debian's 01_debian.conf (greeter-hide-users=true) so slick-greeter
    # pre-selects the user and starts IR auto-scan immediately when LightDM appears.
    if [ -d /etc/lightdm ]; then
        install -d -o root -g root -m 755 /etc/lightdm/lightdm.conf.d
        cat <<'EOF' > "$LIGHTDM_CONFD_FILE"
# Managed by face-auth: show user list so LightDM auto-scans immediately on startup
[Seat:*]
greeter-hide-users=false
EOF
        chmod 644 "$LIGHTDM_CONFD_FILE"
    fi

    echo "   PAM LightDM configurado ($LIGHTDM_PAM: escaneo automático IR + fallback contraseña + keyring)."
}

remove_lightdm_pam() {
    if [ -f "$LIGHTDM_CONFD_FILE" ]; then
        rm -f "$LIGHTDM_CONFD_FILE"
    fi
    if [ ! -f "$LIGHTDM_PAM" ]; then
        return 0
    fi
    if ! grep -q "# BEGIN face-auth" "$LIGHTDM_PAM"; then
        echo "LightDM no tenía bloque face-auth activo."
        return 0
    fi

    local tmp_pam
    tmp_pam=$(mktemp /etc/pam.d/.lightdm.face-auth.XXXXXX)
    chmod 644 "$tmp_pam"

    if ! python3 - "$LIGHTDM_PAM" "$tmp_pam" <<'PYEOF'
import re
import sys
from pathlib import Path

src_path = Path(sys.argv[1])
dst_path = Path(sys.argv[2])
text = src_path.read_text(encoding="utf-8")

block_re = re.compile(r"# BEGIN face-auth\n.*?# END face-auth", re.DOTALL)
new_text = block_re.sub("@include common-auth", text, count=1)
dst_path.write_text(new_text, encoding="utf-8")
PYEOF
    then
        rm -f "$tmp_pam"
        return 1
    fi

    chown root:root "$tmp_pam"
    chmod 644 "$tmp_pam"
    mv -f "$tmp_pam" "$LIGHTDM_PAM"
    echo "Bloque face-auth eliminado de $LIGHTDM_PAM (restaurado @include common-auth)."
}

case "${1:-}" in
    --configure-lightdm)
        configure_lightdm_pam
        exit 0
        ;;
    --remove-lightdm)
        remove_lightdm_pam
        exit 0
        ;;
    "" )
        ;;
    *)
        echo "Uso: sudo $0 [--configure-lightdm | --remove-lightdm]" >&2
        exit 1
        ;;
esac

TARGET_USER="${FACE_AUTH_USER:-${SUDO_USER:-}}"
if [ -z "$TARGET_USER" ] || [ "$TARGET_USER" = "root" ]; then
    TARGET_USER="$(awk -F: '$3 >= 1000 && $3 < 65534 {print $1; exit}' /etc/passwd || true)"
fi
if [ -z "$TARGET_USER" ] || ! getent passwd "$TARGET_USER" >/dev/null 2>&1; then
    echo "Error: no se pudo determinar el usuario destino. Ejecuta con sudo desde tu usuario o define FACE_AUTH_USER=<usuario>." >&2
    exit 1
fi
TARGET_HOME=$(getent passwd "$TARGET_USER" | cut -d: -f6)
USER_SHARE="$TARGET_HOME/.local/share/face-auth"

# Ensure minimal build/runtime dependencies exist on fresh Debian installs
REQUIRED_PKGS=()
command -v gcc >/dev/null 2>&1 || REQUIRED_PKGS+=(gcc)
command -v curl >/dev/null 2>&1 || REQUIRED_PKGS+=(curl)
[ -f /usr/include/security/pam_modules.h ] || REQUIRED_PKGS+=(libpam0g-dev)
python3 -c "import ensurepip, venv" >/dev/null 2>&1 || REQUIRED_PKGS+=(python3-venv)

# If hardware TPM 2.0 exists, collect optional libtss2 libraries for systemd-creds host+tpm2 sealing
OPTIONAL_TPM_PKGS=()
if [ -e /dev/tpmrm0 ] || [ -e /dev/tpm0 ]; then
    if command -v systemd-analyze >/dev/null 2>&1 && ! systemd-analyze has-tpm2 --quiet 2>/dev/null; then
        if command -v apt-cache >/dev/null 2>&1; then
            for tss_pkg in libtss2-esys-3.0.2-0t64 libtss2-rc0t64; do
                if ! dpkg -s "$tss_pkg" >/dev/null 2>&1 && apt-cache show "$tss_pkg" >/dev/null 2>&1; then
                    OPTIONAL_TPM_PKGS+=("$tss_pkg")
                fi
            done
        fi
    fi
fi

if { [ "${#REQUIRED_PKGS[@]}" -gt 0 ] || [ "${#OPTIONAL_TPM_PKGS[@]}" -gt 0 ]; } && command -v apt-get >/dev/null 2>&1; then
    echo "0. Instalando dependencias faltantes (${REQUIRED_PKGS[*]} ${OPTIONAL_TPM_PKGS[*]}) ..."
    # Do not abort if an unrelated third-party apt repository fails to refresh
    if ! apt-get update -qq; then
        echo "   Aviso: algún repositorio externo falló en 'apt-get update'; continuando con la caché disponible." >&2
    fi
    if [ "${#REQUIRED_PKGS[@]}" -gt 0 ]; then
        apt-get install -y "${REQUIRED_PKGS[@]}"
    fi
    if [ "${#OPTIONAL_TPM_PKGS[@]}" -gt 0 ]; then
        if ! apt-get install -y "${OPTIONAL_TPM_PKGS[@]}"; then
            echo "   Aviso: no se pudieron instalar librerías TPM2 opcionales; keyring-sync usará host key." >&2
        fi
    fi
fi

echo "1. Instalando entorno aislado (root:root) en $OPT_DIR ..."
install -d -o root -g root -m 755 "$OPT_DIR" "$OPT_DIR/models"
install -o root -g root -m 644 "$SCRIPT_DIR/face_engine.py" "$OPT_DIR/face_engine.py"
install -o root -g root -m 644 "$SCRIPT_DIR/face_daemon.py" "$OPT_DIR/face_daemon.py"
install -o root -g root -m 755 "$SCRIPT_DIR/face-auth-cli.py" "$OPT_DIR/face-auth-cli.py"

if [ ! -s "$OPT_DIR/models/det_500m.onnx" ] || [ ! -s "$OPT_DIR/models/w600k_mbf.onnx" ]; then
    # Import pre-existing local models only when system models are absent and source files are regular (non-symlink)
    if [ -d "$USER_SHARE/models" ] && [ ! -L "$USER_SHARE/models" ] && \
       [ -f "$USER_SHARE/models/det_500m.onnx" ] && [ ! -L "$USER_SHARE/models/det_500m.onnx" ] && \
       [ -f "$USER_SHARE/models/w600k_mbf.onnx" ] && [ ! -L "$USER_SHARE/models/w600k_mbf.onnx" ]; then
        cp --no-dereference -f "$USER_SHARE/models/det_500m.onnx" "$USER_SHARE/models/w600k_mbf.onnx" "$OPT_DIR/models/"
    fi
fi

if [ ! -s "$OPT_DIR/models/det_500m.onnx" ] || [ ! -s "$OPT_DIR/models/w600k_mbf.onnx" ]; then
    echo "   Descargando modelos InsightFace buffalo_sc (~14 MB) ..."
    TMP_ZIP=$(mktemp /tmp/buffalo_sc.XXXXXX.zip)
    trap 'rm -f "$TMP_ZIP"' EXIT
    curl -fSL "$MODELS_URL" -o "$TMP_ZIP"
    python3 -c "import zipfile, sys; zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])" "$TMP_ZIP" "$OPT_DIR/models"
    rm -f "$TMP_ZIP"
fi
chown -R root:root "$OPT_DIR/models"
chmod 644 "$OPT_DIR/models/"*.onnx

if [ ! -x "$OPT_DIR/venv/bin/python" ] || [ ! -x "$OPT_DIR/venv/bin/pip" ]; then
    echo "   Creando virtualenv de sistema en $OPT_DIR/venv ..."
    rm -rf "$OPT_DIR/venv"
    python3 -m venv "$OPT_DIR/venv"
fi

if ! "$OPT_DIR/venv/bin/python" -c "import numpy, cv2, onnxruntime" >/dev/null 2>&1; then
    echo "   Instalando dependencias Python en $OPT_DIR/venv ..."
    "$OPT_DIR/venv/bin/pip" install --quiet --upgrade pip
    "$OPT_DIR/venv/bin/pip" install --quiet numpy opencv-python-headless onnxruntime
fi
chown -R root:root "$OPT_DIR/venv"

# System-wide CLI wrapper so `sudo face-auth enroll` works cleanly
ln -sf "$OPT_DIR/face-auth-cli.py" /usr/local/bin/face-auth

echo "2. Protegiendo almacenamiento por usuario en $USERS_DIR (0700 root:root) ..."
install -d -o root -g root -m 700 "$DATA_DIR" "$USERS_DIR" "$USERS_DIR/$TARGET_USER"

# Migrate legacy single-user embeddings cleanly into per-user directory
TARGET_EMB="$USERS_DIR/$TARGET_USER/embeddings.npz"
if [ -f "$DATA_DIR/embeddings.npz" ] && [ ! -f "$TARGET_EMB" ]; then
    install -o root -g root -m 600 "$DATA_DIR/embeddings.npz" "$TARGET_EMB"
    rm -f "$DATA_DIR/embeddings.npz"
    echo "   Embeddings migrados a $TARGET_EMB (aislado por usuario)."
elif [ -f "$USER_SHARE/embeddings.npz" ] && [ ! -f "$TARGET_EMB" ]; then
    install -o root -g root -m 600 "$USER_SHARE/embeddings.npz" "$TARGET_EMB"
    rm -f "$USER_SHARE/embeddings.npz"
    echo "   Embeddings migrados desde $USER_SHARE a $TARGET_EMB y copia de usuario eliminada."
fi

echo "3. Compilando e instalando módulo PAM nativo ($PAM_OUT) ..."
install -d -o root -g root -m 755 "$(dirname "$PAM_OUT")"
PAM_TMP=$(mktemp "${PAM_OUT}.XXXXXX")
if ! gcc -O2 -Wall -Wextra -Werror -fPIC -shared -o "$PAM_TMP" "$SCRIPT_DIR/pam_face_auth.c" -lpam; then
    rm -f "$PAM_TMP"
    exit 1
fi
chown root:root "$PAM_TMP"
chmod 644 "$PAM_TMP"
mv -f "$PAM_TMP" "$PAM_OUT"

if [ -f /etc/pam.d/i3lock ] && [ ! -f /etc/pam.d/i3lock.bak ]; then
    cp /etc/pam.d/i3lock /etc/pam.d/i3lock.bak
fi

cat <<'EOF' > /etc/pam.d/i3lock
# PAM configuration for i3lock with hardened local IR facial unlock
# - Pressing Enter with empty password triggers IR face scan (~0.6s).
# - Typing a password skips the camera (<0.05ms) and validates via pam_unix.
-auth sufficient pam_face_auth.so
auth [success=1 default=ignore] pam_unix.so nullok try_first_pass nodelay
auth requisite pam_deny.so
auth required pam_permit.so
@include common-account
@include common-password
@include common-session
EOF
chmod 644 /etc/pam.d/i3lock

if [ -f "$LIGHTDM_PAM" ]; then
    configure_lightdm_pam
fi

echo "4. Instalando servicio systemd del sistema (/etc/systemd/system/face-auth.service) ..."
sed "s/^Environment=FACE_AUTH_USER=.*/Environment=FACE_AUTH_USER=$TARGET_USER/" \
    "$SCRIPT_DIR/face-auth.service" > /etc/systemd/system/face-auth.service
chmod 644 /etc/systemd/system/face-auth.service

systemctl daemon-reload
systemctl enable --now face-auth.service
systemctl restart face-auth.service

echo "Instalación endurecida completada."
if [ -f "$LIGHTDM_PAM" ] && [ ! -f "$USERS_DIR/$TARGET_USER/keyring.cred" ]; then
    echo ""
    echo "Paso opcional recomendado para LightDM (desbloqueo automático de login.keyring con TPM 2.0):"
    echo "  sudo face-auth keyring-sync --user $TARGET_USER"
fi
