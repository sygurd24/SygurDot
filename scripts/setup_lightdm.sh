#!/bin/bash
set -e

export PATH="/usr/sbin:/sbin:$PATH"

echo "Configuring LightDM and Slick Greeter..."

SUDO=""
if [ "$EUID" -ne 0 ]; then
    if ! command -v sudo >/dev/null 2>&1; then
        echo "Error: sudo not found. Install sudo or run as root." >&2
        exit 1
    fi
    SUDO="sudo"
fi

is_pkg_installed() {
    [ "$(dpkg-query -W -f='${db:Status-Status}' "$1" 2>/dev/null || true)" = "installed" ]
}

# Ensure LightDM, Slick Greeter, and GNOME Keyring PAM support are installed
MISSING_LDM_PKGS=()
for pkg in lightdm slick-greeter gnome-keyring libpam-gnome-keyring; do
    is_pkg_installed "$pkg" || MISSING_LDM_PKGS+=("$pkg")
done

if [ "${#MISSING_LDM_PKGS[@]}" -gt 0 ]; then
    echo "Installing missing LightDM packages (${MISSING_LDM_PKGS[*]})..."
    $SUDO apt update || echo "Warning: some apt repository failed to refresh; continuing with local cache..." >&2
    $SUDO apt install -y "${MISSING_LDM_PKGS[@]}"
fi

# Determine Wallpaper
REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WALLPAPER_SRC=""

if [ -f "$REPO_DIR/wallpapers/pantallabloqueo_debian.png" ]; then
    WALLPAPER_SRC="$REPO_DIR/wallpapers/pantallabloqueo_debian.png"
elif [ -f "$REPO_DIR/wallpapers/firewatch_noche.png" ]; then
    WALLPAPER_SRC="$REPO_DIR/wallpapers/firewatch_noche.png"
else
    echo "Warning: No suitable wallpaper found in $REPO_DIR/wallpapers."
fi

# Copy wallpaper to system directory with explicit world-readable permissions for 'lightdm' user
if [ -n "$WALLPAPER_SRC" ]; then
    $SUDO install -d -o root -g root -m 755 /usr/share/backgrounds/my_setup
    $SUDO install -o root -g root -m 644 "$WALLPAPER_SRC" /usr/share/backgrounds/my_setup/login_wallpaper.png
    WALLPAPER_PATH="/usr/share/backgrounds/my_setup/login_wallpaper.png"
    echo "Wallpaper installed to $WALLPAPER_PATH"
else
    WALLPAPER_PATH="/usr/share/backgrounds/default.png"
fi

# Detect Hybrid Graphics accurately (only VGA/3D/Display controllers, not chipsets/NICs)
is_hybrid=0
if command -v lspci >/dev/null 2>&1; then
    GPU_LINES=$(lspci | grep -iE 'vga|3d|display' || true)
    if echo "$GPU_LINES" | grep -qi "NVIDIA" && echo "$GPU_LINES" | grep -qiE "Intel|AMD|Radeon|ATI"; then
        echo "Hybrid Graphics detected. Keeping VT7 and disabling Plymouth 'splash' / TTY1 masking for safety."
        is_hybrid=1
    fi
fi

# Default to minimum-vt=7 so LightDM never collides with getty@tty1 on hybrid GPUs or after revert
write_lightdm_conf() {
    local min_vt="$1"
    echo "Writing /etc/lightdm/lightdm.conf (minimum-vt=${min_vt})..."
    $SUDO install -d -o root -g root -m 755 /etc/lightdm
    cat <<EOF | $SUDO tee /etc/lightdm/lightdm.conf >/dev/null
[Seat:*]
greeter-session=slick-greeter
greeter-hide-users=false
user-session=bspwm
minimum-vt=${min_vt}
EOF
    $SUDO chmod 644 /etc/lightdm/lightdm.conf
}

write_lightdm_conf 7

echo "Writing /etc/lightdm/slick-greeter.conf..."
cat <<EOF | $SUDO tee /etc/lightdm/slick-greeter.conf >/dev/null
[Greeter]
background=$WALLPAPER_PATH
draw-user-backgrounds=false
draw-grid=false
theme-name=Arc-Dark
icon-theme-name=Papirus-Dark
font-name=JetBrainsMono Nerd Font 11
xft-antialias=true
xft-hinting=true
show-clock=true
clock-format=%H:%M
show-keyboard=false
show-a11y=false
show-power=true
show-hostname=false
EOF
$SUDO chmod 644 /etc/lightdm/slick-greeter.conf

# Warn if another display manager is enabled
for dm in gdm3 sddm lxdm; do
    if systemctl is-enabled "$dm" >/dev/null 2>&1; then
        echo "Warning: $dm is enabled. Switching default display manager to LightDM..."
    fi
done

echo "Enabling LightDM Service..."
echo "/usr/sbin/lightdm" | $SUDO tee /etc/X11/default-display-manager >/dev/null
$SUDO systemctl enable -f lightdm

# Integrate local IR facial login into LightDM PAM if face-auth is installed
if [ -f /usr/lib/x86_64-linux-gnu/security/pam_face_auth.so ] && [ -f "$REPO_DIR/face-auth/install-pam.sh" ]; then
    echo "IR face-auth detected. Integrating facial unlock into /etc/pam.d/lightdm..."
    $SUDO bash "$REPO_DIR/face-auth/install-pam.sh" --configure-lightdm
    echo "Tip: para desbloquear login.keyring automáticamente en LightDM con TPM 2.0, ejecuta:"
    echo "  sudo face-auth keyring-sync"
fi

# Helper: safely update /etc/default/grub without duplicating keys, mutating comments, or wiping existing params
update_grub_clean_boot() {
    local action="$1"
    local hybrid="$2"
    $SUDO python3 - "$action" "$hybrid" <<'PYEOF'
import re
import sys
from pathlib import Path

action = sys.argv[1]
is_hybrid = sys.argv[2] == "1"
grub_path = Path("/etc/default/grub")
if not grub_path.is_file():
    sys.exit(0)

text = grub_path.read_text(encoding="utf-8", errors="ignore")
lines = text.splitlines()

CLEAN_PARAMS = [
    "quiet",
    "splash",
    "loglevel=0",
    "udev.log_priority=3",
    "rd.udev.log_priority=3",
    "vt.global_cursor_default=0",
    "systemd.show_status=false",
    "log_buf_len=1M",
    "logo.nologo",
    "fbcon=nodefer",
    "vga=current",
    "vt.default_red=0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0",
    "vt.default_grn=0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0",
    "vt.default_blu=0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0",
]

# Deduplicate GRUB_CMDLINE_LINUX_DEFAULT while preserving all existing tokens (resume=, GPU fixes, etc.)
existing_tokens = []
kept_lines = []
cmdline_idx = None
for line in lines:
    m = re.match(r'^GRUB_CMDLINE_LINUX_DEFAULT="(.*)"\s*$', line)
    if m:
        for tok in m.group(1).split():
            if tok not in existing_tokens:
                existing_tokens.append(tok)
        if cmdline_idx is None:
            cmdline_idx = len(kept_lines)
            kept_lines.append("")
    else:
        kept_lines.append(line)

if cmdline_idx is None:
    cmdline_idx = len(kept_lines)
    kept_lines.append("")

if action == "apply":
    to_add = [p for p in CLEAN_PARAMS if not (is_hybrid and p == "splash")]
    for tok in to_add:
        if tok not in existing_tokens:
            existing_tokens.append(tok)
    if is_hybrid:
        existing_tokens = [t for t in existing_tokens if t != "splash"]
elif action == "revert":
    strip_set = set(CLEAN_PARAMS) - {"quiet"}
    existing_tokens = [t for t in existing_tokens if t not in strip_set]
    if "quiet" not in existing_tokens:
        existing_tokens.insert(0, "quiet")

kept_lines[cmdline_idx] = f'GRUB_CMDLINE_LINUX_DEFAULT="{" ".join(existing_tokens)}"'

def upsert_key(lines_list, key, val):
    pat = re.compile(rf'^{re.escape(key)}=')
    out = []
    replaced = False
    for ln in lines_list:
        if pat.match(ln):
            if not replaced:
                out.append(f"{key}={val}")
                replaced = True
        else:
            out.append(ln)
    if not replaced:
        out.append(f"{key}={val}")
    return out

def remove_key(lines_list, key):
    pat = re.compile(rf'^{re.escape(key)}=')
    return [ln for ln in lines_list if not pat.match(ln)]

if action == "apply":
    kept_lines = upsert_key(kept_lines, "GRUB_TIMEOUT", "0")
    kept_lines = upsert_key(kept_lines, "GRUB_TIMEOUT_STYLE", "hidden")
    kept_lines = upsert_key(kept_lines, "GRUB_RECORDFAIL_TIMEOUT", "0")
    kept_lines = upsert_key(kept_lines, "GRUB_BACKGROUND", '""')
    kept_lines = upsert_key(kept_lines, "GRUB_DISABLE_OS_PROBER", "true")
elif action == "revert":
    kept_lines = upsert_key(kept_lines, "GRUB_TIMEOUT", "5")
    kept_lines = upsert_key(kept_lines, "GRUB_TIMEOUT_STYLE", "menu")
    kept_lines = remove_key(kept_lines, "GRUB_RECORDFAIL_TIMEOUT")
    kept_lines = remove_key(kept_lines, "GRUB_BACKGROUND")
    kept_lines = remove_key(kept_lines, "GRUB_DISABLE_OS_PROBER")
    kept_lines = [
        ("#" + ln if re.match(r'^GRUB_TERMINAL=console\b', ln) else ln)
        for ln in kept_lines
    ]

grub_path.write_text("\n".join(kept_lines) + "\n", encoding="utf-8")
PYEOF
}

# Optional Clean Boot Configuration (GRUB + Plymouth)
echo ""
confirm_clean_boot="n"
if [ -t 0 ]; then
    read -r -p "¿Deseas configurar un inicio limpio (Plymouth + GRUB oculto)? (s/n, o 'r' para REVERTIR cambios): " confirm_clean_boot || confirm_clean_boot="n"
fi

if [[ "$confirm_clean_boot" =~ ^[Ss]$ ]]; then
    echo "Configurando Clean Boot..."

    if [ "$is_hybrid" -eq 0 ]; then
        echo "Masking TTY1 and setting minimum-vt=1 to prevent login prompt flicker..."
        $SUDO systemctl mask getty@tty1.service
        write_lightdm_conf 1

        $SUDO apt update || echo "Warning: some apt repository failed to refresh; continuing with local cache..." >&2
        $SUDO apt install -y plymouth plymouth-themes || echo "Warning: failed to install plymouth." >&2
    fi

    # Install CPU microcode best-effort on x86_64 (may require non-free-firmware)
    if [ "$(uname -m)" = "x86_64" ]; then
        $SUDO apt install -y amd64-microcode intel-microcode 2>/dev/null || true
    fi

    if [ -f /etc/default/grub ]; then
        echo "Configuring GRUB..."
        [ ! -f /etc/default/grub.bak ] && $SUDO cp -p /etc/default/grub /etc/default/grub.bak
        update_grub_clean_boot apply "$is_hybrid"
    fi

    if [ "$is_hybrid" -eq 0 ] && command -v plymouth-set-default-theme >/dev/null 2>&1; then
        echo "Setting Plymouth theme to 'bgrt'..."
        $SUDO plymouth-set-default-theme -R bgrt || echo "Warning: Could not set bgrt theme."
    fi

    if [ -f /etc/grub.d/10_linux ]; then
        $SUDO sed -i 's/quiet_boot="0"/quiet_boot="1"/' /etc/grub.d/10_linux
    fi

    echo "Updating GRUB and Initramfs..."
    command -v update-grub >/dev/null 2>&1 && $SUDO update-grub || true
    command -v update-initramfs >/dev/null 2>&1 && $SUDO update-initramfs -u || true
    echo "¡Configuración de arranque limpio completada!"

elif [[ "$confirm_clean_boot" =~ ^[Rr]$ ]]; then
    echo "Revirtiendo cambios de arranque limpio..."

    if [ -f /etc/default/grub.bak ]; then
        $SUDO cp -p /etc/default/grub.bak /etc/default/grub
        echo "Restaurado /etc/default/grub desde el respaldo."
    elif [ -f /etc/default/grub ]; then
        update_grub_clean_boot revert "$is_hybrid"
    fi

    if [ -f /etc/grub.d/10_linux ]; then
        $SUDO sed -i 's/quiet_boot="1"/quiet_boot="0"/' /etc/grub.d/10_linux
    fi

    $SUDO systemctl unmask getty@tty1.service || true
    write_lightdm_conf 7

    command -v update-grub >/dev/null 2>&1 && $SUDO update-grub || true
    command -v update-initramfs >/dev/null 2>&1 && $SUDO update-initramfs -u || true
    echo "¡Cambios revertidos! El menú de GRUB y la terminal volverán a ser visibles."
fi

echo "Done! Reboot to see changes."
