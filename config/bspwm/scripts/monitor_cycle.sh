#!/bin/bash

# Alternar entre monitores / escritorios externos con Ctrl+Shift+Tab (estilo Alt+Tab).
# IMPORTANTE: NO usar ~@Control_L/~@Control_R en sxhkdrc, porque capturar Control
# globalmente en X11 rompe Ctrl+V / Ctrl+Shift+V y el pegado de xdotool (Whisper/Greenclip).
# En su lugar, cuando se pulsa Ctrl+Shift+Tab, se comprueba el estado de Control mediante
# XQueryKeymap (solo lectura, sin grab) para limpiar el archivo de estado al soltar Ctrl.
STATE_FILE="/tmp/bspwm_monitor_tab_state"

mapfile -t MONITORS < <(bspc query -M --names 2>/dev/null)
COUNT=${#MONITORS[@]}

if [ "$COUNT" -le 1 ]; then
    exit 0
fi

CURRENT=$(bspc query -M -m focused --names 2>/dev/null)

cycle_next() {
    for i in "${!MONITORS[@]}"; do
        if [[ "${MONITORS[$i]}" == "$CURRENT" ]]; then
            local next_idx=$(( (i + 1) % COUNT ))
            bspc monitor -f "${MONITORS[$next_idx]}"
            return
        fi
    done
    bspc monitor -f "${MONITORS[0]}"
}

watch_ctrl_release() {
    python3 - "$STATE_FILE" <<'PY' >/dev/null 2>&1 &
import ctypes, os, sys, time

state_file = sys.argv[1]
try:
    x11 = ctypes.CDLL("libX11.so.6")
    x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
    x11.XOpenDisplay.restype = ctypes.c_void_p
    x11.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    x11.XKeysymToKeycode.restype = ctypes.c_uint
    x11.XQueryKeymap.argtypes = [ctypes.c_void_p, ctypes.c_char * 32]
    x11.XCloseDisplay.argtypes = [ctypes.c_void_p]

    dpy = x11.XOpenDisplay(None)
    if not dpy:
        raise RuntimeError("no display")
    # XK_Control_L = 0xffe3, XK_Control_R = 0xffe4
    kcs = [kc for kc in (x11.XKeysymToKeycode(dpy, 0xFFE3), x11.XKeysymToKeycode(dpy, 0xFFE4)) if kc]
    keymap = (ctypes.c_char * 32)()
    deadline = time.monotonic() + 15.0
    while time.monotonic() < deadline and os.path.exists(state_file):
        x11.XQueryKeymap(dpy, keymap)
        raw = bytes(keymap)
        ctrl_down = any((raw[kc // 8] & (1 << (kc % 8))) != 0 for kc in kcs)
        if not ctrl_down:
            break
        time.sleep(0.04)
    x11.XCloseDisplay(dpy)
except Exception:
    time.sleep(0.8)
finally:
    try:
        os.unlink(state_file)
    except OSError:
        pass
PY
}

if [ -f "$STATE_FILE" ]; then
    # Ctrl sigue presionado: ciclar al siguiente monitor conectado
    cycle_next
else
    # Primera pulsación: alternar al último monitor enfocado (o al siguiente)
    touch "$STATE_FILE"
    LAST_MON=$(bspc query -M -m last --names 2>/dev/null)
    if [ -n "$LAST_MON" ] && [ "$LAST_MON" != "$CURRENT" ]; then
        bspc monitor -f "$LAST_MON"
    else
        cycle_next
    fi
    watch_ctrl_release
fi
