#!/bin/sh
# bspwm external_rules_command client.
# Consulta al daemon window_origin_tracker.py por socket Unix (timeout corto,
# fail-open si no está activo). NUNCA llama a bspc para evitar deadlocks.

DISP_NUM="${DISPLAY:-:0}"
DISP_NUM="${DISP_NUM#*:}"
DISP_NUM="${DISP_NUM%%.*}"
DISP_KEY=$(printf '%s' "$DISP_NUM" | tr -cd 'A-Za-z0-9_-')
[ -n "$DISP_KEY" ] || DISP_KEY="0"
SOCK="${XDG_RUNTIME_DIR:-/tmp}/bspwm-window-origin-$(id -u)-${DISP_KEY}.sock"

[ -S "$SOCK" ] || exit 0

exec python3 -S -c '
import json, socket, sys

sock_path = sys.argv[1]
payload = json.dumps({
    "cmd": "rule",
    "wid": sys.argv[2],
    "class": sys.argv[3],
    "instance": sys.argv[4],
    "consequences": sys.argv[5],
}) + "\n"

try:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(0.25)
        s.connect(sock_path)
        s.sendall(payload.encode("utf-8"))
        s.shutdown(socket.SHUT_WR)
        chunks = []
        while True:
            data = s.recv(4096)
            if not data:
                break
            chunks.append(data)
        out = b"".join(chunks).decode("utf-8", "replace").strip()
        if out:
            sys.stdout.write(out + "\n")
except Exception:
    pass
' "$SOCK" "$1" "$2" "$3" "$4"
