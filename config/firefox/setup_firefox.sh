#!/bin/bash
# setup_firefox.sh - Configures Firefox to stay in bspwm tiles during fullscreen.

set -euo pipefail

SUDO=""
if [ "$EUID" -ne 0 ]; then
    if ! command -v sudo >/dev/null 2>&1; then
        echo "Error: sudo not found. Run as root or install sudo." >&2
        exit 1
    fi
    SUDO="sudo"
fi

DOTFILES_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
POLICIES_SRC="$DOTFILES_DIR/config/firefox/policies.json"

echo "Configuring Firefox global policies..."

if [ -f "$POLICIES_SRC" ]; then
    sed -i 's/"full-screen-api.ignore-widgets":\s*{\s*"Value":\s*false/"full-screen-api.ignore-widgets": { "Value": true/g' "$POLICIES_SRC"
    $SUDO install -d -o root -g root -m 755 /etc/firefox/policies
    $SUDO install -o root -g root -m 644 "$POLICIES_SRC" /etc/firefox/policies/policies.json

    for ff_install in "/usr/lib/firefox" "/usr/lib/firefox-esr"; do
        if [ -d "$ff_install" ]; then
            $SUDO install -d -o root -g root -m 755 "$ff_install/distribution"
            $SUDO install -o root -g root -m 644 "$POLICIES_SRC" "$ff_install/distribution/policies.json"
        fi
    done
fi

echo "Configuring Firefox user profiles..."
for ff_dir in "$HOME/.mozilla/firefox" "$HOME/.config/mozilla/firefox"; do
    if [ -d "$ff_dir" ]; then
        find "$ff_dir" -maxdepth 1 -type d -name "*.*" | while read -r profile; do
            [ "$(basename "$profile")" = "firefox" ] && continue
            [ ! -f "$profile/prefs.js" ] && [ ! -f "$profile/user.js" ] && continue

            echo "Applying settings to profile: $(basename "$profile")"
            cat > "$profile/user.js" <<'EOF'
user_pref("full-screen-api.ignore-widgets", true);
user_pref("full-screen-api.transition-duration.enter", "0 0");
user_pref("full-screen-api.transition-duration.leave", "0 0");
user_pref("full-screen-api.warning.timeout", 0);
EOF
        done
    fi
done

echo "Ensuring bspwm rules are active..."
if [ -f "$DOTFILES_DIR/config/bspwm/bspwmrc" ] && ! grep -q "bspc rule -a 'Firefox' state=tiled" "$DOTFILES_DIR/config/bspwm/bspwmrc"; then
    sed -i "/# Reglas de Firefox/a bspc rule -a 'firefox' state=tiled focus=on follow=on\nbspc rule -a 'Firefox' state=tiled focus=on follow=on" "$DOTFILES_DIR/config/bspwm/bspwmrc"
fi

# Safe on TTY / fresh netinstall when bspwm is not running yet
if [ -n "${DISPLAY:-}" ] && command -v bspc >/dev/null 2>&1 && pgrep -x bspwm >/dev/null 2>&1; then
    bspc wm -r || true
fi

echo "SUCCESS: YouTube fullscreen should now stay within the bspwm mosaic."
echo "Please restart Firefox to apply changes."
