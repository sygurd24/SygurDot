#!/usr/bin/env bash

# Cargar configuración de locale y zona horaria
[ -f "$HOME/.config/dotfiles/locale.sh" ] && . "$HOME/.config/dotfiles/locale.sh"

# Evitar instancias duplicadas si varios eventos RandR/config recargan a la vez
LOCK_FILE="${XDG_RUNTIME_DIR:-/tmp}/polybar-launch-${UID}.lock"
exec 9>"$LOCK_FILE"
flock -w 10 9 || exit 0

# Terminar las instancias de barra que ya se estén ejecutando
pkill -x polybar 2>/dev/null || true
pkill -f '^python3 .*polybar/scripts/(bspwm|volume|brightness|battery)-dynamic\.py' 2>/dev/null || true
pkill -f '^python3 .*polybar/scripts/mic-status\.py' 2>/dev/null || true
pkill -f '^/bin/(ba)?sh .*polybar/scripts/wifi-status\.sh' 2>/dev/null || true
# Limpiar procesos huérfanos 'pactl subscribe' y 'bspc subscribe' (PPID=1)
pkill -u "$UID" -P 1 -f '^pactl subscribe$' 2>/dev/null || true
pkill -u "$UID" -P 1 -f '^bspc subscribe' 2>/dev/null || true

# Esperar a que los procesos se hayan cerrado (con timeout)
timeout=25
while pgrep -u "$UID" -x polybar >/dev/null; do
  if [ "$timeout" -le 0 ]; then
    pkill -9 -x polybar 2>/dev/null || true
    break
  fi
  timeout=$((timeout - 1))
  sleep 0.2
done

# Cargar módulos habilitados desde archivo de configuración
POLY_CONF="$HOME/.config/dotfiles/polybar_modules_enabled"
DEFAULT_MODULES="date temperature cpu memory nvidia npu pulseaudio mic wlan bluetooth battery powermenu"

if [ -f "$POLY_CONF" ]; then
    ENABLED_MODULES=$(cat "$POLY_CONF")
else
    ENABLED_MODULES="$DEFAULT_MODULES"
fi

CENTER_MODULES=""
RIGHT_MODULES=""

for mod in $ENABLED_MODULES; do
    if [ "$mod" = "date" ]; then
        has_date=1
    elif [ "$mod" = "camera" ]; then
        has_camera=1
    else
        if [ -z "$RIGHT_MODULES" ]; then
            RIGHT_MODULES="$mod"
        else
            RIGHT_MODULES="$RIGHT_MODULES $mod"
        fi
    fi
done

if [ "${has_camera:-0}" -eq 1 ] && [ "${has_date:-0}" -eq 1 ]; then
    CENTER_MODULES="camera date"
elif [ "${has_camera:-0}" -eq 1 ]; then
    CENTER_MODULES="camera"
elif [ "${has_date:-0}" -eq 1 ]; then
    CENTER_MODULES="date"
fi

# Lanzar una barra por cada monitor lógico activo (respetando external_polybar en monitors.json)
# Usamos export para que Polybar vea las variables de entorno
export POLYBAR_MODULES_CENTER="$CENTER_MODULES"
export POLYBAR_MODULES_RIGHT="$RIGHT_MODULES"

EXTERNAL_POLYBAR="true"
MONITORS_CONF="$HOME/.config/dotfiles/monitors.json"
if [ -f "$MONITORS_CONF" ] && command -v python3 >/dev/null 2>&1; then
    EXTERNAL_POLYBAR=$(python3 - "$MONITORS_CONF" <<'PY' 2>/dev/null || echo "true"
import json, sys
try:
    d = json.load(open(sys.argv[1], "r", encoding="utf-8"))
    print("false" if d.get("external_polybar") is False else "true")
except Exception:
    print("true")
PY
)
fi

PRIMARY_MON=""
if command -v xrandr >/dev/null 2>&1; then
    PRIMARY_MON=$(xrandr --listmonitors 2>/dev/null | awk 'NR>1 && $2 ~ /\*/ {print $NF; exit}' || true)
fi

MONITORS=""
if command -v bspc >/dev/null 2>&1; then
    MONITORS=$(bspc query -M --names 2>/dev/null || true)
fi
if [ -z "$MONITORS" ] && command -v xrandr >/dev/null 2>&1; then
    MONITORS=$(xrandr --listmonitors 2>/dev/null | awk 'NR>1 {print $NF}' || true)
fi

if [ -z "$PRIMARY_MON" ] && [ -n "$MONITORS" ]; then
    PRIMARY_MON=$(printf '%s\n' "$MONITORS" | head -n 1)
fi

pick_bar_for_monitor() {
    local mon="$1"
    local geom w h
    geom=$(xrandr --listmonitors 2>/dev/null | awk -v m="$mon" 'NR>1 && $NF==m {print $3; exit}')
    w=$(printf '%s' "$geom" | sed -n 's|^\([0-9]*\)/.*|\1|p')
    h=$(printf '%s' "$geom" | sed -n 's|^.*x\([0-9]*\)/.*|\1|p')
    if [ -n "$w" ] && [ -n "$h" ] && { [ "$w" -lt 1600 ] || [ "$h" -lt 900 ]; }; then
        echo "compact"
    else
        echo "example"
    fi
}

if [ -n "$MONITORS" ]; then
    while IFS= read -r mon; do
        [ -z "$mon" ] && continue
        if [ "$EXTERNAL_POLYBAR" = "false" ] && [ "$mon" != "$PRIMARY_MON" ]; then
            command -v bspc >/dev/null 2>&1 && bspc config -m "$mon" top_padding 0 2>/dev/null || true
            continue
        fi
        BAR_NAME=$(pick_bar_for_monitor "$mon")
        MONITOR="$mon" polybar "$BAR_NAME" 9>&- & disown
    done <<< "$MONITORS"
else
    polybar example 9>&- & disown
fi


# Kill existing temperature daemon if running
pkill -f '^/bin/bash .*temperature-daemon\.sh' 2>/dev/null || true

# Start temperature daemon
~/.config/polybar/scripts/temperature-daemon.sh 9>&- & disown

echo "Polybar lanzada..."
