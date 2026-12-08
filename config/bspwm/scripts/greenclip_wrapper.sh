#!/bin/bash
# Clipboard manager: greenclip history -> rofi dmenu -> clipboard -> auto-paste
# Called directly by sxhkd on Super+V

exec python3 - "$@" <<'PY'
from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import time
import tomllib

HOME = Path.home()
GREENCLIP_BIN = HOME / ".local/bin/greenclip"
GREENCLIP_CONF = HOME / ".config/greenclip.toml"
ROFI_THEME = HOME / ".config/rofi/clipboard.rasi"
CLIP_IMAGE_HELPER = HOME / ".config/bspwm/scripts/clipboard_image.py"

IMAGE_TAGS: dict[int, tuple[str, str]] = {
    1: ("png", "image/png"),
    2: ("jpeg", "image/jpeg"),
    3: ("bmp", "image/bmp"),
}
IMAGE_PREFIXES: dict[str, tuple[str, str]] = {
    "image/png ": ("png", "image/png"),
    "image/jpeg ": ("jpeg", "image/jpeg"),
    "image/bmp ": ("bmp", "image/bmp"),
}
TERMINAL_CLASSES = {
    "kitty",
    "alacritty",
    "urxvt",
    "xterm",
    "uxterm",
    "st",
    "st-256color",
    "gnome-terminal",
    "gnome-terminal-server",
    "xfce4-terminal",
    "konsole",
    "wezterm",
    "org.wezfurlong.wezterm",
    "foot",
    "tilix",
    "terminator",
}
MAX_DISPLAY_CHARS = 4000


def load_config() -> tuple[Path, Path, list[str]]:
    history_file = HOME / ".cache/greenclip.history"
    image_dir = Path("/tmp/greenclip")
    static_history: list[str] = []

    if GREENCLIP_CONF.is_file():
        try:
            cfg = tomllib.loads(GREENCLIP_CONF.read_text(encoding="utf-8"))
            gc = cfg.get("greenclip", {})
            if isinstance(gc.get("history_file"), str) and gc["history_file"]:
                history_file = Path(os.path.expandvars(gc["history_file"])).expanduser()
            if isinstance(gc.get("image_cache_directory"), str) and gc["image_cache_directory"]:
                image_dir = Path(os.path.expandvars(gc["image_cache_directory"])).expanduser()
            if isinstance(gc.get("static_history"), list):
                static_history = [str(item) for item in gc["static_history"] if str(item)]
        except Exception:
            pass

    return history_file, image_dir, static_history


def parse_history_file(history_file: Path) -> list[tuple] | None:
    """Parse greenclip v4.2 binary history to preserve exact multiline UTF-8 bytes."""
    if not history_file.is_file():
        return None
    try:
        data = history_file.read_bytes()
    except OSError:
        return None
    if not data:
        return []
    if len(data) < 8:
        return None

    try:
        off = 0
        (count,) = struct.unpack_from(">Q", data, off)
        off += 8
        if count > 10000:
            return None

        entries: list[tuple] = []
        for _ in range(count):
            (app_len,) = struct.unpack_from(">Q", data, off)
            off += 8 + app_len
            if off >= len(data):
                return None
            tag = data[off]
            off += 1
            (sel_len,) = struct.unpack_from(">Q", data, off)
            off += 8
            if off + sel_len > len(data):
                return None
            payload = data[off : off + sel_len]
            off += sel_len

            if tag == 0:
                if payload:
                    entries.append(("text", payload))
            elif tag in IMAGE_TAGS:
                ext, mime = IMAGE_TAGS[tag]
                img_id = payload.decode("utf-8", "replace").strip()
                if img_id:
                    entries.append(("image", ext, mime, img_id))
            else:
                return None

        if off != len(data):
            return None
        return entries
    except struct.error:
        return None


def read_history_fallback() -> list[tuple]:
    """Fallback to `greenclip print` if binary history cannot be parsed."""
    if not GREENCLIP_BIN.is_file():
        return []
    try:
        proc = subprocess.run(
            [str(GREENCLIP_BIN), "print"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=1.5,
        )
    except Exception:
        return []
    if not proc.stdout:
        return []

    entries: list[tuple] = []
    for raw_line in proc.stdout.splitlines():
        if not raw_line:
            continue
        text = raw_line.decode("utf-8", "replace")
        matched = False
        for prefix, (ext, mime) in IMAGE_PREFIXES.items():
            if text.startswith(prefix):
                img_id = text.rsplit(" ", 1)[-1].strip()
                if img_id:
                    entries.append(("image", ext, mime, img_id))
                matched = True
                break
        if not matched:
            entries.append(("text", raw_line))
    return entries


def format_display_text(raw: bytes) -> str:
    text = raw.decode("utf-8", "replace")
    # Strip rofi dmenu metadata delimiters (\0 and \x1f) and flatten newlines cleanly.
    text = text.replace("\x00", "").replace("\x1f", "")
    text = text.replace("\r\n", " ").replace("\r", " ").replace("\n", " ")
    if len(text) > MAX_DISPLAY_CHARS:
        text = text[:MAX_DISPLAY_CHARS] + "…"
    return text


def build_rofi_input(entries: list[tuple], image_dir: Path) -> bytes:
    rows: list[bytes] = []
    for entry in entries:
        if entry[0] == "image":
            _, ext, _, img_id = entry
            img_path = image_dir / f"{img_id}.{ext}"
            if img_path.is_file():
                rows.append(f"Image {img_id}\x00icon\x1f{img_path}\n".encode("utf-8", "surrogateescape"))
            else:
                rows.append(f"Image {img_id}\n".encode("utf-8", "replace"))
        else:
            _, raw = entry
            rows.append((format_display_text(raw) + "\n").encode("utf-8", "replace"))
    return b"".join(rows)


def copy_text(raw: bytes) -> bool:
    if shutil.which("xclip"):
        try:
            # Keep stdin connected to the pipe (do NOT redirect stdin to /dev/null),
            # while detaching stdout/stderr so xclip's background daemon cannot block callers.
            proc = subprocess.Popen(
                ["xclip", "-i", "-selection", "clipboard"],
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                start_new_session=True,
            )
            proc.communicate(raw, timeout=5)
            return proc.returncode == 0
        except Exception:
            return False

    if shutil.which("xsel"):
        try:
            proc = subprocess.Popen(
                ["xsel", "--clipboard", "--input"],
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                start_new_session=True,
            )
            proc.communicate(raw, timeout=5)
            return proc.returncode == 0
        except Exception:
            return False

    return False


def copy_image(img_path: Path, mime: str) -> bool:
    if not img_path.is_file():
        return False

    if os.access(CLIP_IMAGE_HELPER, os.X_OK):
        try:
            res = subprocess.run(
                [str(CLIP_IMAGE_HELPER), str(img_path)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
            )
            if res.returncode == 0:
                return True
        except Exception:
            pass

    if shutil.which("xclip"):
        try:
            proc = subprocess.Popen(
                ["xclip", "-selection", "clipboard", "-t", mime, "-i", str(img_path)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                start_new_session=True,
            )
            proc.wait(timeout=3)
            return proc.returncode == 0
        except Exception:
            return False

    return False


def get_window_classes(wid: str) -> set[str]:
    if not wid or not shutil.which("xprop"):
        return set()
    try:
        out = subprocess.check_output(
            ["xprop", "-id", wid, "WM_CLASS"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=1,
        )
    except Exception:
        return set()
    return {tok.lower() for tok in re.findall(r'"([^"]*)"', out)}


def auto_paste(is_image: bool) -> None:
    xdotool = shutil.which("xdotool")
    if not xdotool:
        return

    time.sleep(0.12)
    wid = ""
    classes: set[str] = set()
    for _ in range(4):
        try:
            wid = subprocess.check_output(
                [xdotool, "getactivewindow"],
                text=True,
                stderr=subprocess.DEVNULL,
                timeout=1,
            ).strip()
        except Exception:
            wid = ""
        if wid:
            classes = get_window_classes(wid)
            if "rofi" not in classes:
                break
        time.sleep(0.04)

    if not wid or "rofi" in classes:
        return

    shortcut = "ctrl+shift+v" if (not is_image and bool(classes & TERMINAL_CLASSES)) else "ctrl+v"
    try:
        subprocess.run(
            [xdotool, "key", "--clearmodifiers", shortcut],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=2,
        )
    except Exception:
        pass


def main() -> int:
    history_file, image_dir, static_history = load_config()

    entries = parse_history_file(history_file)
    if entries is None:
        time.sleep(0.03)
        entries = parse_history_file(history_file)
    if entries is None:
        entries = read_history_fallback()
    else:
        for item in static_history:
            entries.append(("text", item.encode("utf-8")))

    if not entries:
        return 0

    rofi_cmd = [
        "rofi",
        "-dmenu",
        "-i",
        "-no-custom",
        "-format",
        "i",
        "-p",
        " Clipboard",
        "-theme",
        str(ROFI_THEME),
    ]
    try:
        res = subprocess.run(
            rofi_cmd,
            input=build_rofi_input(entries, image_dir),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        return 1

    if res.returncode != 0:
        return 0

    choice_str = res.stdout.decode("utf-8", "replace").strip()
    try:
        idx = int(choice_str)
    except ValueError:
        return 0
    if not (0 <= idx < len(entries)):
        return 0

    selected = entries[idx]
    if selected[0] == "image":
        _, ext, mime, img_id = selected
        img_path = image_dir / f"{img_id}.{ext}"
        if not copy_image(img_path, mime):
            return 0
        auto_paste(is_image=True)
    else:
        _, raw = selected
        if not copy_text(raw):
            return 1
        auto_paste(is_image=False)

    return 0


if __name__ == "__main__":
    sys.exit(main())
PY
