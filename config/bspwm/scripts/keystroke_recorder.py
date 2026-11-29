#!/usr/bin/env python3
"""Toggleable X11 keystroke-to-text recorder for bspwm/sxhkd.

First invocation starts recording typed text across X11 windows using
`xinput test-xi2` and `libxkbcommon-x11` (supporting shifts, AltGr, CapsLock,
dead keys / accents, BackSpace, Tab, and Return). Second invocation stops
recording and saves two timestamped `.txt` files in `$HOME`:
- `grabacion_<fecha>_con_backspace.txt`: keeps all typed text and marks each
  BackSpace press as `[BS]`.
- `grabacion_<fecha>_sin_backspace.txt`: applies BackSpace deletions to produce
  the clean final text.
"""

import argparse
import ctypes
from datetime import datetime
import fcntl
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import time

PID_FILE = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / "keystroke_recorder.pid"
LOCK_FILE = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / "keystroke_recorder.lock"
LOG_FILE = Path("/tmp/keystroke_recorder.log")
NOTIFY_REPLACE_ID = "991055"
BACKSPACE_MARKER = "[BS]"

# XKB constants (from XKB.h / xkbcommon.h / xkbcommon-compose.h / xkbcommon-keysyms.h)
XKB_USE_CORE_KBD = 0x0100
XKB_STATE_MODS_EFFECTIVE = 1 << 3

XKB_COMPOSE_NOTHING = 0
XKB_COMPOSE_COMPOSING = 1
XKB_COMPOSE_COMPOSED = 2
XKB_COMPOSE_CANCELLED = 3

XKB_KEY_BackSpace = 0xFF08
XKB_KEY_Tab = 0xFF09
XKB_KEY_Return = 0xFF0D
XKB_KEY_Escape = 0xFF1B
XKB_KEY_KP_Tab = 0xFF89
XKB_KEY_KP_Enter = 0xFF8D

EVENT_HEADER_RE = re.compile(r"^EVENT type (\d+) \(([^)]+)\)")
DETAIL_RE = re.compile(r"^\s+detail:\s+(\d+)")


class XkbStateRec(ctypes.Structure):
    """Mirrors XkbStateRec from <X11/extensions/XKBstr.h>."""

    _fields_ = [
        ("group", ctypes.c_ubyte),
        ("locked_group", ctypes.c_ubyte),
        ("base_group", ctypes.c_ushort),
        ("latched_group", ctypes.c_ushort),
        ("mods", ctypes.c_ubyte),
        ("base_mods", ctypes.c_ubyte),
        ("latched_mods", ctypes.c_ubyte),
        ("locked_mods", ctypes.c_ubyte),
        ("compat_state", ctypes.c_ubyte),
        ("grab_mods", ctypes.c_ubyte),
        ("compat_grab_mods", ctypes.c_ubyte),
        ("lookup_mods", ctypes.c_ubyte),
        ("compat_lookup_mods", ctypes.c_ubyte),
        ("ptr_buttons", ctypes.c_ushort),
    ]


def notify(
    title: str,
    body: str,
    icon: str = "input-keyboard",
    urgency: str = "normal",
    timeout_ms: int = 3500,
) -> None:
    """Send a desktop notification via dunstify or notify-send."""
    dunstify = shutil.which("dunstify")
    if dunstify:
        cmd = [
            dunstify,
            "-a", "KeystrokeRecorder",
            "-u", urgency,
            "-r", NOTIFY_REPLACE_ID,
            "-t", str(timeout_ms),
            "-i", icon,
            title,
            body,
        ]
    elif shutil.which("notify-send"):
        cmd = ["notify-send", "-u", urgency, "-t", str(timeout_ms), "-i", icon, title, body]
    else:
        return
    try:
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        pass


class XkbResolver:
    """Resolves X11 keycodes to UTF-8 text using live XKB state from the X server."""

    def __init__(self) -> None:
        self._xcb = ctypes.CDLL("libxcb.so.1")
        self._x11 = ctypes.CDLL("libX11.so.6")
        self._xkb = ctypes.CDLL("libxkbcommon.so.0")
        self._xkb_x11 = ctypes.CDLL("libxkbcommon-x11.so.0")
        self._configure_signatures()

        self._conn = self._xcb.xcb_connect(None, None)
        if not self._conn or self._xcb.xcb_connection_has_error(self._conn):
            raise RuntimeError("No se pudo conectar al servidor X11 (XCB).")

        self._dpy = self._x11.XOpenDisplay(None)
        if not self._dpy:
            self._xcb.xcb_disconnect(self._conn)
            self._conn = None
            raise RuntimeError("No se pudo abrir el display X11 (Xlib).")

        ok = self._xkb_x11.xkb_x11_setup_xkb_extension(
            self._conn, 1, 0, 0, None, None, None, None
        )
        if not ok:
            raise RuntimeError("No se pudo inicializar la extensión XKB X11.")

        dev_id = self._xkb_x11.xkb_x11_get_core_keyboard_device_id(self._conn)
        if dev_id < 0:
            raise RuntimeError("No se encontró el teclado principal de X11.")

        self._ctx = self._xkb.xkb_context_new(0)
        self._keymap = self._xkb_x11.xkb_x11_keymap_new_from_device(
            self._ctx, self._conn, dev_id, 0
        )
        self._state = self._xkb_x11.xkb_x11_state_new_from_device(
            self._keymap, self._conn, dev_id
        )
        if not self._ctx or not self._keymap or not self._state:
            raise RuntimeError("No se pudo cargar el keymap/estado XKB.")

        self._compose_table = None
        self._compose_state = None
        for loc in self._candidate_locales():
            table = self._xkb.xkb_compose_table_new_from_locale(self._ctx, loc.encode(), 0)
            if table:
                self._compose_table = table
                self._compose_state = self._xkb.xkb_compose_state_new(table, 0)
                break

    def _configure_signatures(self) -> None:
        self._xcb.xcb_connect.argtypes = [ctypes.c_char_p, ctypes.POINTER(ctypes.c_int)]
        self._xcb.xcb_connect.restype = ctypes.c_void_p
        self._xcb.xcb_connection_has_error.argtypes = [ctypes.c_void_p]
        self._xcb.xcb_connection_has_error.restype = ctypes.c_int
        self._xcb.xcb_disconnect.argtypes = [ctypes.c_void_p]

        self._x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        self._x11.XOpenDisplay.restype = ctypes.c_void_p
        self._x11.XkbGetState.argtypes = [
            ctypes.c_void_p, ctypes.c_uint, ctypes.POINTER(XkbStateRec)
        ]
        self._x11.XkbGetState.restype = ctypes.c_int
        self._x11.XCloseDisplay.argtypes = [ctypes.c_void_p]

        self._xkb.xkb_context_new.argtypes = [ctypes.c_int]
        self._xkb.xkb_context_new.restype = ctypes.c_void_p
        self._xkb.xkb_context_unref.argtypes = [ctypes.c_void_p]
        self._xkb.xkb_keymap_unref.argtypes = [ctypes.c_void_p]
        self._xkb.xkb_state_unref.argtypes = [ctypes.c_void_p]
        self._xkb.xkb_state_update_mask.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32,
            ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32,
        ]
        self._xkb.xkb_state_update_mask.restype = ctypes.c_int
        self._xkb.xkb_state_key_get_one_sym.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        self._xkb.xkb_state_key_get_one_sym.restype = ctypes.c_uint32
        self._xkb.xkb_state_key_get_utf8.argtypes = [
            ctypes.c_void_p, ctypes.c_uint32, ctypes.c_char_p, ctypes.c_size_t
        ]
        self._xkb.xkb_state_key_get_utf8.restype = ctypes.c_int
        self._xkb.xkb_state_mod_name_is_active.argtypes = [
            ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int
        ]
        self._xkb.xkb_state_mod_name_is_active.restype = ctypes.c_int

        self._xkb.xkb_compose_table_new_from_locale.argtypes = [
            ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int
        ]
        self._xkb.xkb_compose_table_new_from_locale.restype = ctypes.c_void_p
        self._xkb.xkb_compose_table_unref.argtypes = [ctypes.c_void_p]
        self._xkb.xkb_compose_state_new.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self._xkb.xkb_compose_state_new.restype = ctypes.c_void_p
        self._xkb.xkb_compose_state_unref.argtypes = [ctypes.c_void_p]
        self._xkb.xkb_compose_state_feed.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        self._xkb.xkb_compose_state_feed.restype = ctypes.c_int
        self._xkb.xkb_compose_state_get_status.argtypes = [ctypes.c_void_p]
        self._xkb.xkb_compose_state_get_status.restype = ctypes.c_int
        self._xkb.xkb_compose_state_get_utf8.argtypes = [
            ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t
        ]
        self._xkb.xkb_compose_state_get_utf8.restype = ctypes.c_int
        self._xkb.xkb_compose_state_reset.argtypes = [ctypes.c_void_p]

        self._xkb_x11.xkb_x11_setup_xkb_extension.argtypes = [
            ctypes.c_void_p, ctypes.c_uint16, ctypes.c_uint16, ctypes.c_int,
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
        ]
        self._xkb_x11.xkb_x11_setup_xkb_extension.restype = ctypes.c_int
        self._xkb_x11.xkb_x11_get_core_keyboard_device_id.argtypes = [ctypes.c_void_p]
        self._xkb_x11.xkb_x11_get_core_keyboard_device_id.restype = ctypes.c_int32
        self._xkb_x11.xkb_x11_keymap_new_from_device.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int32, ctypes.c_int
        ]
        self._xkb_x11.xkb_x11_keymap_new_from_device.restype = ctypes.c_void_p
        self._xkb_x11.xkb_x11_state_new_from_device.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int32
        ]
        self._xkb_x11.xkb_x11_state_new_from_device.restype = ctypes.c_void_p

    @staticmethod
    def _candidate_locales() -> list[str]:
        candidates = []
        for var in ("LC_ALL", "LC_CTYPE", "LANG"):
            val = os.environ.get(var)
            if val and val not in candidates:
                candidates.append(val)
        for fallback in ("en_US.UTF-8", "C.UTF-8", "C"):
            if fallback not in candidates:
                candidates.append(fallback)
        return candidates

    def sync_live_state(self) -> None:
        """Query the live XKB modifier/layout state directly from the X server."""
        st = XkbStateRec()
        if self._x11.XkbGetState(self._dpy, XKB_USE_CORE_KBD, ctypes.byref(st)) == 0:
            self._xkb.xkb_state_update_mask(
                self._state,
                st.base_mods,
                st.latched_mods,
                st.locked_mods,
                st.base_group,
                st.latched_group,
                st.locked_group,
            )

    def _has_shortcut_modifier(self) -> bool:
        for mod_name in (b"Control", b"Mod1", b"Mod4"):
            if self._xkb.xkb_state_mod_name_is_active(
                self._state, mod_name, XKB_STATE_MODS_EFFECTIVE
            ) > 0:
                return True
        return False

    def _get_utf8(self, keycode: int) -> str:
        buf = ctypes.create_string_buffer(64)
        length = self._xkb.xkb_state_key_get_utf8(self._state, keycode, buf, len(buf))
        if length <= 0:
            return ""
        return buf.value.decode("utf-8", errors="ignore")

    def _compose_utf8(self) -> str:
        if not self._compose_state:
            return ""
        buf = ctypes.create_string_buffer(64)
        length = self._xkb.xkb_compose_state_get_utf8(self._compose_state, buf, len(buf))
        if length <= 0:
            return ""
        return buf.value.decode("utf-8", errors="ignore")

    @staticmethod
    def _is_printable(text: str) -> bool:
        if not text:
            return False
        return all(ord(ch) >= 0x20 and ord(ch) != 0x7F for ch in text)

    def handle_keypress(
        self,
        keycode: int,
        clean_buffer: list[str],
        with_bs_buffer: list[str] | None = None,
        sync: bool = True,
    ) -> None:
        """Resolve a RawKeyPress keycode using live X11 modifiers and update buffers."""
        if sync:
            self.sync_live_state()

        if self._has_shortcut_modifier():
            return

        def append_text(value: str) -> None:
            clean_buffer.append(value)
            if with_bs_buffer is not None:
                with_bs_buffer.append(value)

        sym = self._xkb.xkb_state_key_get_one_sym(self._state, keycode)
        utf8 = self._get_utf8(keycode)

        if sym == XKB_KEY_BackSpace:
            if (
                self._compose_state
                and self._xkb.xkb_compose_state_get_status(self._compose_state)
                == XKB_COMPOSE_COMPOSING
            ):
                self._xkb.xkb_compose_state_reset(self._compose_state)
            elif clean_buffer:
                clean_buffer.pop()
            if with_bs_buffer is not None:
                with_bs_buffer.append(BACKSPACE_MARKER)
            return

        if sym in (XKB_KEY_Return, XKB_KEY_KP_Enter):
            if self._compose_state:
                self._xkb.xkb_compose_state_reset(self._compose_state)
            append_text("\n")
            return

        if sym in (XKB_KEY_Tab, XKB_KEY_KP_Tab):
            if self._compose_state:
                self._xkb.xkb_compose_state_reset(self._compose_state)
            append_text("\t")
            return

        if sym == XKB_KEY_Escape:
            if self._compose_state:
                self._xkb.xkb_compose_state_reset(self._compose_state)
            return

        if self._compose_state:
            self._xkb.xkb_compose_state_feed(self._compose_state, sym)
            status = self._xkb.xkb_compose_state_get_status(self._compose_state)
            if status == XKB_COMPOSE_COMPOSING:
                return
            if status == XKB_COMPOSE_COMPOSED:
                composed = self._compose_utf8()
                self._xkb.xkb_compose_state_reset(self._compose_state)
                if self._is_printable(composed):
                    append_text(composed)
                return
            if status == XKB_COMPOSE_CANCELLED:
                self._xkb.xkb_compose_state_reset(self._compose_state)

        if self._is_printable(utf8):
            append_text(utf8)

    def close(self) -> None:
        if self._compose_state:
            self._xkb.xkb_compose_state_unref(self._compose_state)
        if self._compose_table:
            self._xkb.xkb_compose_table_unref(self._compose_table)
        if self._state:
            self._xkb.xkb_state_unref(self._state)
        if self._keymap:
            self._xkb.xkb_keymap_unref(self._keymap)
        if self._ctx:
            self._xkb.xkb_context_unref(self._ctx)
        if self._dpy:
            self._x11.XCloseDisplay(self._dpy)
        if self._conn:
            self._xcb.xcb_disconnect(self._conn)


def is_recorder_pid(pid: int) -> bool:
    """Verify that a PID corresponds to a running keystroke_recorder.py daemon."""
    try:
        os.kill(pid, 0)
    except OSError:
        return False

    cmdline_path = Path(f"/proc/{pid}/cmdline")
    try:
        cmdline = cmdline_path.read_bytes().decode("utf-8", errors="ignore")
    except OSError:
        return False
    return "keystroke_recorder.py" in cmdline and "--record" in cmdline


def read_running_pid() -> int | None:
    if not PID_FILE.exists():
        return None
    try:
        pid = int(PID_FILE.read_text().strip())
    except (OSError, ValueError):
        return None
    if is_recorder_pid(pid):
        return pid
    PID_FILE.unlink(missing_ok=True)
    return None


def unique_output_paths() -> tuple[Path, Path]:
    """Generate a non-colliding timestamped pair of .txt paths inside $HOME.

    Returns (with_backspace_path, without_backspace_path).
    """
    home = Path.home()
    stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    with_bs = home / f"grabacion_{stamp}_con_backspace.txt"
    without_bs = home / f"grabacion_{stamp}_sin_backspace.txt"
    counter = 1
    while with_bs.exists() or without_bs.exists():
        with_bs = home / f"grabacion_{stamp}_{counter}_con_backspace.txt"
        without_bs = home / f"grabacion_{stamp}_{counter}_sin_backspace.txt"
        counter += 1
    return with_bs, without_bs


def run_recorder() -> int:
    """Run the foreground keystroke recording loop until signaled to stop."""
    PID_FILE.write_text(str(os.getpid()))
    resolver = XkbResolver()
    clean_buffer: list[str] = []
    with_bs_buffer: list[str] = []
    stop_requested = False
    xinput_proc: subprocess.Popen[str] | None = None

    def handle_stop(_signum: int, _frame: object) -> None:
        nonlocal stop_requested
        stop_requested = True
        if xinput_proc is not None and xinput_proc.poll() is None:
            xinput_proc.terminate()

    signal.signal(signal.SIGTERM, handle_stop)
    signal.signal(signal.SIGINT, handle_stop)

    try:
        cmd = ["stdbuf", "-oL", "xinput", "test-xi2", "--root", "Virtual core keyboard"]
        xinput_proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        notify(
            "Grabación de teclado",
            "Grabando lo que escribes...\nPresiona Super + Shift + R para guardar.",
            icon="input-keyboard",
            timeout_ms=3000,
        )

        in_keypress = False
        assert xinput_proc.stdout is not None
        for line in xinput_proc.stdout:
            if stop_requested:
                break
            header_match = EVENT_HEADER_RE.match(line)
            if header_match:
                in_keypress = header_match.group(2) == "RawKeyPress"
                continue

            if in_keypress:
                detail_match = DETAIL_RE.match(line)
                if detail_match:
                    keycode = int(detail_match.group(1))
                    resolver.handle_keypress(keycode, clean_buffer, with_bs_buffer)
                    in_keypress = False
    finally:
        if xinput_proc is not None:
            if xinput_proc.poll() is None:
                xinput_proc.terminate()
                try:
                    xinput_proc.wait(timeout=1.0)
                except subprocess.TimeoutExpired:
                    xinput_proc.kill()
        resolver.close()
        PID_FILE.unlink(missing_ok=True)

    with_bs_text = "".join(with_bs_buffer)
    clean_text = "".join(clean_buffer)
    with_bs_path, without_bs_path = unique_output_paths()
    with_bs_path.write_text(with_bs_text, encoding="utf-8")
    without_bs_path.write_text(clean_text, encoding="utf-8")

    notify(
        "Grabación guardada",
        (
            f"Con BackSpace: ~/{with_bs_path.name} ({len(with_bs_text)} chars)\n"
            f"Sin BackSpace: ~/{without_bs_path.name} ({len(clean_text)} chars)"
        ),
        icon="text-x-generic",
        timeout_ms=5000,
    )
    return 0


def toggle_recorder() -> int:
    """Start recording if stopped, or stop and save if already recording."""
    with open(LOCK_FILE, "w") as lock_fp:
        fcntl.flock(lock_fp, fcntl.LOCK_EX)
        pid = read_running_pid()
        if pid is not None:
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                PID_FILE.unlink(missing_ok=True)
                return 1

            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline and is_recorder_pid(pid):
                time.sleep(0.05)
            return 0

        with open(LOG_FILE, "a") as log_fp:
            proc = subprocess.Popen(
                [sys.executable, str(Path(__file__).resolve()), "--record"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=log_fp,
                start_new_session=True,
            )

        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            if PID_FILE.exists():
                break
            if proc.poll() is not None:
                notify(
                    "Grabación de teclado",
                    "Error al iniciar la grabación. Revisa /tmp/keystroke_recorder.log",
                    icon="dialog-error",
                    urgency="critical",
                )
                return 1
            time.sleep(0.03)
        return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Toggleable keystroke recorder for X11.")
    parser.add_argument(
        "--record",
        action="store_true",
        help="Run the recording daemon directly (internal use).",
    )
    parser.add_argument(
        "--toggle",
        action="store_true",
        help="Toggle recording on/off (default action).",
    )
    args = parser.parse_args()

    if args.record:
        return run_recorder()
    return toggle_recorder()


if __name__ == "__main__":
    raise SystemExit(main())
