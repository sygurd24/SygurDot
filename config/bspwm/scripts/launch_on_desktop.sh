#!/bin/sh
# Captura el escritorio actual de bspwm antes de lanzar una aplicación y propaga
# el contexto por:
# 1) Session ID (SID) único del kernel (registrado en window_origin_tracker.py):
#    sobrevive aunque apps Electron/Chromium (Discord, Chrome, Obsidian, VS Code)
#    sobrescriban /proc/<pid>/environ con setproctitle.
# 2) Variables de entorno BSPWM_LAUNCH_* (para apps nativas, Steam, Flatpak,
#    AppImages y recuperación vía crashpad-handler).

if [ "$#" -eq 0 ]; then
    exit 0
fi

# Primer ingreso: limpiar cualquier contexto heredado de una terminal padre
# y capturar el escritorio actualmente enfocado antes de crear nueva sesión.
if [ -z "${_BSPWM_LAUNCH_DETACHED:-}" ]; then
    unset BSPWM_LAUNCH_DESKTOP BSPWM_LAUNCH_TOKEN BSPWM_LAUNCH_TS
    LAUNCH_DESKTOP=$(bspc query -D -d focused 2>/dev/null || true)
    if [ -n "$LAUNCH_DESKTOP" ]; then
        export BSPWM_LAUNCH_DESKTOP="$LAUNCH_DESKTOP"
    fi
    if command -v setsid >/dev/null 2>&1; then
        export _BSPWM_LAUNCH_DETACHED=1
        exec setsid "$0" "$@"
    fi
fi
unset _BSPWM_LAUNCH_DETACHED

if [ -n "${BSPWM_LAUNCH_DESKTOP:-}" ]; then
    export BSPWM_LAUNCH_TOKEN="launch_$$_$(date +%s%N 2>/dev/null || date +%s)"
    export BSPWM_LAUNCH_TS="$(date +%s.%N 2>/dev/null || date +%s)"

    DISP_NUM="${DISPLAY:-:0}"
    DISP_NUM="${DISP_NUM#*:}"
    DISP_NUM="${DISP_NUM%%.*}"
    DISP_KEY=$(printf '%s' "$DISP_NUM" | tr -cd 'A-Za-z0-9_-')
    [ -n "$DISP_KEY" ] || DISP_KEY="0"
    SOCK="${XDG_RUNTIME_DIR:-/tmp}/bspwm-window-origin-$(id -u)-${DISP_KEY}.sock"

    if [ -S "$SOCK" ]; then
        python3 -S -c '
import json, socket, sys
try:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(0.15)
        s.connect(sys.argv[1])
        payload = json.dumps({
            "cmd": "register_launch",
            "sid": int(sys.argv[2]),
            "token": sys.argv[3],
            "desktop": sys.argv[4],
            "ts": float(sys.argv[5]),
        }) + "\n"
        s.sendall(payload.encode("utf-8"))
except Exception:
    pass
' "$SOCK" "$$" "$BSPWM_LAUNCH_TOKEN" "$BSPWM_LAUNCH_DESKTOP" "$BSPWM_LAUNCH_TS" 2>/dev/null || true
    fi
fi

exec "$@"
