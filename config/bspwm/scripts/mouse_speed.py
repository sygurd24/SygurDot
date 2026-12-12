#!/usr/bin/env python3
"""Mouse Speed — Visual and CLI mouse sensitivity controller for X11 (libinput/xinput).

Features:
  - Lists connected mice and touchpads with bus/product metadata.
  - Real-time adjustment of libinput Accel Speed (-1.0..+1.0), Acceleration Profile
    (Flat vs Adaptive), Coordinate Transformation Matrix multiplier (0.15x..3.00x),
    Natural Scrolling, Left-Handed mode, Scroll Pixel Distance, and Enable/Disable.
  - Interactive in-app sensitivity test pad with live pointer speed and accuracy targets.
  - Profile persistence (~/.config/mouse-speed/config.json).
  - Hotplug auto-detection in GUI and lightweight background watcher (--startup / --watch)
    started from bspwmrc that re-applies saved profiles on login and USB reconnect.

Usage:
  mouse-speed                        Launch GTK3 graphical interface
  mouse-speed --list                 List connected pointer devices
  mouse-speed --apply                Apply saved profiles to connected devices
  mouse-speed --startup              Session startup hook (called from bspwmrc)
  mouse-speed --watch                Watch USB/input hotplug and auto-apply profiles
  mouse-speed --set ID_OR_NAME ...   Modify a device from the terminal
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import fcntl
import json
import math
import os
from pathlib import Path
import random
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from typing import Any

CONFIG_DIR = Path.home() / ".config/mouse-speed"
CONFIG_FILE = CONFIG_DIR / "config.json"
RUNTIME_DIR = Path(os.environ.get("XDG_RUNTIME_DIR") or "/tmp")
WATCH_LOCK_FILE = RUNTIME_DIR / f"mouse-speed-watch-{os.getuid()}.lock"

BUS_NAMES = {
    "0003": "USB",
    "0005": "Bluetooth",
    "0011": "PS/2",
    "0018": "I2C",
    "0019": "Host",
    "0006": "Virtual",
}


# ---------------------------------------------------------------------------
# Backend: xinput / libinput discovery & control
# ---------------------------------------------------------------------------


@dataclass
class PointerDevice:
    device_id: int
    name: str
    is_touchpad: bool = False
    bus_type: str = ""
    device_node: str = ""
    product_id: str = ""
    enabled: bool = True

    has_accel_speed: bool = False
    accel_speed: float = 0.0
    accel_speed_default: float = 0.0

    accel_profiles_available: list[int] = field(default_factory=list)
    accel_profile_enabled: list[int] = field(default_factory=list)
    accel_profile_default: list[int] = field(default_factory=list)

    has_matrix: bool = False
    matrix_values: list[float] = field(
        default_factory=lambda: [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0]
    )
    matrix_scale: float = 1.0
    matrix_is_simple: bool = True

    has_natural_scrolling: bool = False
    natural_scrolling: bool = False
    natural_scrolling_default: bool = False

    has_left_handed: bool = False
    left_handed: bool = False
    left_handed_default: bool = False

    has_scroll_distance: bool = False
    scroll_distance: int = 15
    scroll_distance_default: int = 15

    @property
    def profile_key(self) -> str:
        if self.product_id:
            return f"{self.name}|{self.product_id}"
        return self.name

    @property
    def current_accel_profile(self) -> str:
        """Return 'flat', 'adaptive', 'custom', or ''."""
        if len(self.accel_profile_enabled) >= 2 and self.accel_profile_enabled[1] == 1:
            return "flat"
        if len(self.accel_profile_enabled) >= 1 and self.accel_profile_enabled[0] == 1:
            return "adaptive"
        if len(self.accel_profile_enabled) >= 3 and self.accel_profile_enabled[2] == 1:
            return "custom"
        return ""

    @property
    def default_accel_profile(self) -> str:
        if len(self.accel_profile_default) >= 2 and self.accel_profile_default[1] == 1:
            return "flat"
        if len(self.accel_profile_default) >= 1 and self.accel_profile_default[0] == 1:
            return "adaptive"
        return "adaptive"

    @property
    def supports_flat(self) -> bool:
        return len(self.accel_profiles_available) >= 2 and self.accel_profiles_available[1] == 1

    @property
    def supports_adaptive(self) -> bool:
        return len(self.accel_profiles_available) >= 1 and self.accel_profiles_available[0] == 1

    @property
    def product_id_hex(self) -> str:
        if ":" not in self.product_id:
            return ""
        try:
            v, p = self.product_id.split(":", 1)
            return f"{int(v):04x}:{int(p):04x}"
        except ValueError:
            return self.product_id

    @property
    def kind_label(self) -> str:
        if self.is_touchpad:
            return "Touchpad"
        if self.has_accel_speed:
            return "Mouse"
        return "Auxiliar"


def _run_xinput(args: list[str], check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["xinput", *args],
        capture_output=True,
        text=True,
        check=check,
        timeout=5,
    )


def _read_bus_type(device_node: str) -> str:
    if not device_node:
        return ""
    event_name = Path(device_node).name
    bustype_path = Path("/sys/class/input") / event_name / "device/id/bustype"
    try:
        raw = bustype_path.read_text(encoding="utf-8").strip().lower()
        return BUS_NAMES.get(raw, raw.upper())
    except OSError:
        return ""


def _parse_int_list(raw: str) -> list[int]:
    result: list[int] = []
    for part in raw.split(","):
        part = part.strip()
        if not part or part.startswith("<"):
            continue
        try:
            result.append(int(part))
        except ValueError:
            pass
    return result


def _parse_float_list(raw: str) -> list[float]:
    result: list[float] = []
    for part in raw.split(","):
        part = part.strip()
        if not part or part.startswith("<"):
            continue
        try:
            result.append(float(part))
        except ValueError:
            pass
    return result


def inspect_device(device_id: int, name: str) -> PointerDevice | None:
    try:
        res = _run_xinput(["list-props", str(device_id)], check=True)
    except (subprocess.SubprocessError, OSError):
        return None

    dev = PointerDevice(device_id=device_id, name=name)
    props: dict[str, str] = {}

    for line in res.stdout.splitlines()[1:]:
        m = re.match(r"^\s+(.+?)\s+\(\d+\):\s*(.*)$", line)
        if m:
            props[m.group(1).strip()] = m.group(2).strip()

    if "Device Enabled" in props:
        dev.enabled = props["Device Enabled"].strip() == "1"

    if "Device Node" in props:
        dev.device_node = props["Device Node"].strip().strip('"')
        dev.bus_type = _read_bus_type(dev.device_node)

    if "Device Product ID" in props:
        ids = _parse_int_list(props["Device Product ID"])
        if len(ids) >= 2:
            dev.product_id = f"{ids[0]}:{ids[1]}"

    dev.is_touchpad = (
        "libinput Tapping Enabled" in props
        or "touchpad" in name.lower()
        or "trackpad" in name.lower()
    )

    if "libinput Accel Speed" in props:
        vals = _parse_float_list(props["libinput Accel Speed"])
        if vals:
            dev.has_accel_speed = True
            dev.accel_speed = vals[0]
    if "libinput Accel Speed Default" in props:
        vals = _parse_float_list(props["libinput Accel Speed Default"])
        if vals:
            dev.accel_speed_default = vals[0]

    if "libinput Accel Profiles Available" in props:
        dev.accel_profiles_available = _parse_int_list(props["libinput Accel Profiles Available"])
    if "libinput Accel Profile Enabled" in props:
        dev.accel_profile_enabled = _parse_int_list(props["libinput Accel Profile Enabled"])
    if "libinput Accel Profile Enabled Default" in props:
        dev.accel_profile_default = _parse_int_list(props["libinput Accel Profile Enabled Default"])

    if "Coordinate Transformation Matrix" in props:
        mat = _parse_float_list(props["Coordinate Transformation Matrix"])
        if len(mat) == 9:
            dev.has_matrix = True
            dev.matrix_values = mat
            dev.matrix_is_simple = (
                abs(mat[1]) < 1e-4
                and abs(mat[2]) < 1e-4
                and abs(mat[3]) < 1e-4
                and abs(mat[5]) < 1e-4
                and abs(mat[6]) < 1e-4
                and abs(mat[7]) < 1e-4
                and abs(mat[8] - 1.0) < 1e-4
                and mat[0] > 0.0
                and mat[4] > 0.0
            )
            if dev.matrix_is_simple:
                dev.matrix_scale = round((mat[0] + mat[4]) / 2.0, 3)
            else:
                dev.matrix_scale = round(mat[0], 3)

    if "libinput Natural Scrolling Enabled" in props:
        dev.has_natural_scrolling = True
        dev.natural_scrolling = props["libinput Natural Scrolling Enabled"].strip() == "1"
    if "libinput Natural Scrolling Enabled Default" in props:
        dev.natural_scrolling_default = (
            props["libinput Natural Scrolling Enabled Default"].strip() == "1"
        )

    if "libinput Left Handed Enabled" in props:
        dev.has_left_handed = True
        dev.left_handed = props["libinput Left Handed Enabled"].strip() == "1"
    if "libinput Left Handed Enabled Default" in props:
        dev.left_handed_default = props["libinput Left Handed Enabled Default"].strip() == "1"

    if "libinput Scrolling Pixel Distance" in props:
        vals = _parse_int_list(props["libinput Scrolling Pixel Distance"])
        if vals:
            dev.has_scroll_distance = True
            dev.scroll_distance = vals[0]
    if "libinput Scrolling Pixel Distance Default" in props:
        vals = _parse_int_list(props["libinput Scrolling Pixel Distance Default"])
        if vals:
            dev.scroll_distance_default = vals[0]

    return dev


def list_pointer_devices(include_auxiliary: bool = False) -> list[PointerDevice]:
    """List connected X11 slave pointer devices sorted with external mice first."""
    try:
        res = _run_xinput(["list", "--short"], check=True)
    except (subprocess.SubprocessError, OSError):
        return []

    devices: list[PointerDevice] = []
    for line in res.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        raw_name, raw_id, raw_role = parts[0], parts[1], parts[2]
        role_lower = raw_role.lower()
        if "pointer" not in role_lower or "slave" not in role_lower:
            continue
        name = re.sub(r"^[\s⎡⎜⎣∼↳]+", "", raw_name).strip()
        if "XTEST" in name or name.startswith("Virtual core"):
            continue
        m_id = re.search(r"id=(\d+)", raw_id)
        if not m_id:
            continue
        dev_id = int(m_id.group(1))
        dev = inspect_device(dev_id, name)
        if dev is None:
            continue
        if not include_auxiliary and not dev.has_accel_speed:
            continue
        devices.append(dev)

    def sort_key(d: PointerDevice) -> tuple[int, int, int, str, int]:
        # Priority: 0 = External Mouse (USB/BT), 1 = Other Mouse, 2 = Touchpad, 3 = Auxiliary
        if not d.has_accel_speed:
            group = 3
        elif d.is_touchpad:
            group = 2
        elif d.bus_type in ("USB", "Bluetooth"):
            group = 0
        else:
            group = 1
        return (
            group,
            0 if d.enabled else 1,
            0 if d.bus_type == "USB" else 1,
            d.name.lower(),
            d.device_id,
        )

    devices.sort(key=sort_key)
    return devices


def set_accel_speed(device_id: int, speed: float) -> bool:
    clamped = max(-1.0, min(1.0, float(speed)))
    try:
        _run_xinput(["set-prop", str(device_id), "libinput Accel Speed", f"{clamped:.4f}"])
        return True
    except (subprocess.SubprocessError, OSError):
        return False


def set_accel_profile(device: PointerDevice, profile: str) -> bool:
    n = len(device.accel_profiles_available)
    if n < 2:
        return False
    vec = ["0"] * n
    if profile == "flat" and device.supports_flat:
        vec[1] = "1"
    elif profile == "adaptive" and device.supports_adaptive:
        vec[0] = "1"
    else:
        return False
    try:
        _run_xinput(["set-prop", str(device.device_id), "libinput Accel Profile Enabled", *vec])
        return True
    except (subprocess.SubprocessError, OSError):
        return False


def set_matrix_scale(device_id: int, scale: float) -> bool:
    clamped = max(0.10, min(3.50, float(scale)))
    s = f"{clamped:.4f}"
    try:
        _run_xinput(
            [
                "set-prop",
                str(device_id),
                "Coordinate Transformation Matrix",
                s, "0", "0",
                "0", s, "0",
                "0", "0", "1",
            ]
        )
        return True
    except (subprocess.SubprocessError, OSError):
        return False


def set_natural_scrolling(device_id: int, enabled: bool) -> bool:
    try:
        _run_xinput(
            ["set-prop", str(device_id), "libinput Natural Scrolling Enabled", "1" if enabled else "0"]
        )
        return True
    except (subprocess.SubprocessError, OSError):
        return False


def set_left_handed(device_id: int, enabled: bool) -> bool:
    try:
        _run_xinput(
            ["set-prop", str(device_id), "libinput Left Handed Enabled", "1" if enabled else "0"]
        )
        return True
    except (subprocess.SubprocessError, OSError):
        return False


def set_scroll_distance(device_id: int, distance: int) -> bool:
    clamped = max(10, min(50, int(round(distance))))
    try:
        _run_xinput(["set-prop", str(device_id), "libinput Scrolling Pixel Distance", str(clamped)])
        return True
    except (subprocess.SubprocessError, OSError):
        return False


def set_device_enabled(device_id: int, enabled: bool) -> bool:
    try:
        _run_xinput(["set-prop", str(device_id), "Device Enabled", "1" if enabled else "0"])
        return True
    except (subprocess.SubprocessError, OSError):
        return False


def reset_device_defaults(device: PointerDevice) -> bool:
    ok = True
    if device.has_accel_speed:
        ok = set_accel_speed(device.device_id, device.accel_speed_default) and ok
    if len(device.accel_profiles_available) >= 2:
        ok = set_accel_profile(device, device.default_accel_profile) and ok
    if device.has_matrix and device.matrix_is_simple:
        ok = set_matrix_scale(device.device_id, 1.0) and ok
    if device.has_natural_scrolling:
        ok = set_natural_scrolling(device.device_id, device.natural_scrolling_default) and ok
    if device.has_left_handed:
        ok = set_left_handed(device.device_id, device.left_handed_default) and ok
    if device.has_scroll_distance:
        ok = set_scroll_distance(device.device_id, device.scroll_distance_default) and ok
    if not device.enabled:
        ok = set_device_enabled(device.device_id, True) and ok
    return ok


# ---------------------------------------------------------------------------
# Persistence & Lightweight Hotplug Watcher (bspwmrc-native)
# ---------------------------------------------------------------------------


def load_config() -> dict[str, Any]:
    default_cfg: dict[str, Any] = {"version": 1, "autostart": True, "devices": {}}
    if not CONFIG_FILE.exists():
        return default_cfg
    try:
        data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("devices"), dict):
            return default_cfg
        if "autostart" not in data:
            data["autostart"] = True
        return data
    except (OSError, json.JSONDecodeError):
        return default_cfg


def save_config(cfg: dict[str, Any]) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, CONFIG_FILE)


def get_saved_profile(cfg: dict[str, Any], device: PointerDevice) -> dict[str, Any] | None:
    devices_map = cfg.get("devices", {})
    if device.profile_key in devices_map:
        return devices_map[device.profile_key]
    if device.name in devices_map:
        return devices_map[device.name]
    for saved in devices_map.values():
        if isinstance(saved, dict) and saved.get("name") == device.name:
            return saved
    return None


def save_device_profile(device: PointerDevice) -> dict[str, Any]:
    cfg = load_config()
    entry: dict[str, Any] = {
        "name": device.name,
        "product_id": device.product_id,
        "enabled": device.enabled,
    }
    if device.has_accel_speed:
        entry["accel_speed"] = round(device.accel_speed, 4)
    if device.current_accel_profile in ("flat", "adaptive"):
        entry["accel_profile"] = device.current_accel_profile
    if device.has_matrix and device.matrix_is_simple:
        entry["matrix_scale"] = round(device.matrix_scale, 4)
    if device.has_natural_scrolling:
        entry["natural_scrolling"] = device.natural_scrolling
    if device.has_left_handed:
        entry["left_handed"] = device.left_handed
    if device.has_scroll_distance:
        entry["scroll_distance"] = int(device.scroll_distance)

    cfg.setdefault("devices", {})[device.profile_key] = entry
    save_config(cfg)
    return entry


def delete_device_profile(device: PointerDevice) -> bool:
    cfg = load_config()
    devices_map = cfg.get("devices", {})
    removed = False
    for key in [device.profile_key, device.name]:
        if key in devices_map:
            del devices_map[key]
            removed = True
    if removed:
        save_config(cfg)
    return removed


def apply_saved_profiles(verbose: bool = False) -> int:
    cfg = load_config()
    if not cfg.get("devices"):
        return 0
    devices = list_pointer_devices(include_auxiliary=False)
    applied = 0
    for dev in devices:
        saved = get_saved_profile(cfg, dev)
        if not saved:
            continue
        if "accel_profile" in saved and len(dev.accel_profiles_available) >= 2:
            set_accel_profile(dev, str(saved["accel_profile"]))
        if "accel_speed" in saved and dev.has_accel_speed:
            set_accel_speed(dev.device_id, float(saved["accel_speed"]))
        if "matrix_scale" in saved and dev.has_matrix and dev.matrix_is_simple:
            set_matrix_scale(dev.device_id, float(saved["matrix_scale"]))
        if "natural_scrolling" in saved and dev.has_natural_scrolling:
            set_natural_scrolling(dev.device_id, bool(saved["natural_scrolling"]))
        if "left_handed" in saved and dev.has_left_handed:
            set_left_handed(dev.device_id, bool(saved["left_handed"]))
        if "scroll_distance" in saved and dev.has_scroll_distance:
            set_scroll_distance(dev.device_id, int(saved["scroll_distance"]))
        if "enabled" in saved:
            enabled_count = sum(1 for d in devices if d.enabled)
            if saved["enabled"] or enabled_count > 1:
                set_device_enabled(dev.device_id, bool(saved["enabled"]))
        applied += 1
        if verbose:
            print(
                f"Aplicado: {dev.name} (id={dev.device_id}) -> "
                f"vel={saved.get('accel_speed')}, perfil={saved.get('accel_profile')}, "
                f"matriz={saved.get('matrix_scale', 1.0)}x"
            )
    return applied


def _get_running_watch_pid() -> int | None:
    if not WATCH_LOCK_FILE.exists():
        return None
    try:
        with open(WATCH_LOCK_FILE, "r+", encoding="utf-8") as fh:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                return None
            except BlockingIOError:
                fh.seek(0)
                raw = fh.read().strip()
                return int(raw) if raw.isdigit() else -1
    except OSError:
        return None


def is_watch_daemon_running() -> bool:
    return _get_running_watch_pid() is not None


def stop_watch_daemon() -> None:
    pid = _get_running_watch_pid()
    if pid and pid > 0 and pid != os.getpid():
        try:
            cmdline = Path(f"/proc/{pid}/cmdline").read_bytes()
            if b"mouse_speed.py" in cmdline and b"--watch" in cmdline:
                os.kill(pid, signal.SIGTERM)
                return
        except OSError:
            pass
    # Fallback cleanup if PID wasn't readable
    subprocess.run(["pkill", "-f", "mouse_speed\\.py --watch"], check=False, capture_output=True)


def start_watch_daemon() -> bool:
    if is_watch_daemon_running():
        return True
    try:
        subprocess.Popen(
            [sys.executable, str(Path(__file__).resolve()), "--watch"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return True
    except OSError:
        return False


def is_autostart_enabled() -> bool:
    return bool(load_config().get("autostart", True))


def set_autostart_enabled(enabled: bool) -> tuple[bool, str]:
    """Toggle automatic profile apply on bspwm startup and USB reconnect."""
    try:
        cfg = load_config()
        cfg["autostart"] = bool(enabled)
        save_config(cfg)
        if enabled:
            if cfg.get("devices"):
                start_watch_daemon()
                return True, "Auto-aplicar activado (inicio de sesión + reconexión USB)"
            return True, "Auto-aplicar activado (se iniciará al guardar un perfil)"
        stop_watch_daemon()
        return True, "Auto-aplicar desactivado"
    except OSError as exc:
        return False, f"Error guardando configuración: {exc}"


def run_startup_hook() -> int:
    """Called from bspwmrc on session start/reload. Exits fast if nothing to apply."""
    cfg = load_config()
    if not cfg.get("autostart", True) or not cfg.get("devices"):
        return 0
    # Wait briefly so bspwmrc's background default touchpad xinput commands finish first
    time.sleep(0.35)
    # Replace process with --watch so cmdline always matches '--watch' for stop/reload
    os.execv(
        sys.executable,
        [sys.executable, str(Path(__file__).resolve()), "--watch", "--quiet"],
    )


def run_watch_daemon(verbose: bool = True) -> int:
    """Apply saved profiles immediately and re-apply whenever input devices are plugged in."""
    if not os.environ.get("DISPLAY"):
        return 0

    try:
        WATCH_LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
        lock_fh = open(WATCH_LOCK_FILE, "a+", encoding="utf-8")
        fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (BlockingIOError, OSError):
        return 0

    try:
        lock_fh.seek(0)
        lock_fh.truncate()
        lock_fh.write(f"{os.getpid()}\n")
        lock_fh.flush()
    except OSError:
        pass

    stop_event = threading.Event()
    udev_proc_ref: list[subprocess.Popen[str] | None] = [None]

    def _handle_sig(_signum: int, _frame: Any) -> None:
        stop_event.set()
        p = udev_proc_ref[0]
        if p is not None:
            try:
                p.terminate()
            except OSError:
                pass

    signal.signal(signal.SIGTERM, _handle_sig)
    signal.signal(signal.SIGINT, _handle_sig)
    signal.signal(signal.SIGHUP, _handle_sig)

    # Initial apply (retry a few times in case X11 is still initializing)
    for _ in range(5):
        if stop_event.is_set():
            break
        try:
            apply_saved_profiles(verbose=verbose)
            break
        except Exception:
            time.sleep(0.8)

    if stop_event.is_set():
        lock_fh.close()
        return 0

    if not shutil.which("udevadm"):
        known: set[tuple[int, str]] = set()
        try:
            while not stop_event.is_set():
                cfg = load_config()
                if not cfg.get("autostart", True):
                    break
                devs = list_pointer_devices(include_auxiliary=False)
                sig = {(d.device_id, d.name) for d in devs}
                if sig != known:
                    known = sig
                    apply_saved_profiles(verbose=verbose)
                stop_event.wait(2.5)
        finally:
            lock_fh.close()
        return 0

    proc = subprocess.Popen(
        ["udevadm", "monitor", "--udev", "--subsystem-match=input"],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        bufsize=1,
    )
    udev_proc_ref[0] = proc
    if stop_event.is_set():
        proc.terminate()

    debounce_timer: threading.Timer | None = None
    timer_lock = threading.Lock()

    def _apply_if_enabled() -> None:
        cfg = load_config()
        if not cfg.get("autostart", True):
            stop_event.set()
            try:
                proc.terminate()
            except OSError:
                pass
            return
        apply_saved_profiles(verbose=verbose)

    def _schedule_apply() -> None:
        nonlocal debounce_timer
        with timer_lock:
            if debounce_timer is not None:
                debounce_timer.cancel()
            debounce_timer = threading.Timer(0.7, _apply_if_enabled)
            debounce_timer.daemon = True
            debounce_timer.start()

    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            if stop_event.is_set():
                break
            if " add " in line and ("/event" in line or "/mouse" in line):
                _schedule_apply()
    finally:
        with timer_lock:
            if debounce_timer is not None:
                debounce_timer.cancel()
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
        try:
            lock_fh.close()
        except OSError:
            pass
    return 0


# ---------------------------------------------------------------------------
# GTK3 Graphical User Interface
# ---------------------------------------------------------------------------


def launch_gui() -> int:
    try:
        import gi

        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        from gi.repository import Gdk, GLib, Gtk, Pango
    except Exception as exc:
        print(f"Error cargando GTK3 (PyGObject): {exc}", file=sys.stderr)
        print("Asegúrate de tener instalados python3-gi, python3-gi-cairo y gir1.2-gtk-3.0.", file=sys.stderr)
        print("Usa --list o --set desde la terminal como alternativa.", file=sys.stderr)
        return 1

    if not os.environ.get("DISPLAY"):
        print("Error: variable DISPLAY no definida (se requiere X11).", file=sys.stderr)
        return 1

    GLib.set_prgname("mouse-speed")
    GLib.set_application_name("Mouse Speed")
    Gdk.set_program_class("MouseSpeed")

    CSS = b"""
    window {
        background-color: #1c2026;
        color: #e6edf3;
    }
    headerbar {
        background-color: #161a20;
        border-bottom: 1px solid #2b323d;
        padding: 4px 10px;
    }
    .sidebar {
        background-color: #171b21;
        border-right: 1px solid #2b323d;
    }
    .sidebar-title {
        font-size: 11px;
        font-weight: 700;
        letter-spacing: 0.8px;
        color: #7d8999;
    }
    .device-list {
        background-color: transparent;
    }
    .device-list row {
        border-radius: 8px;
        margin: 3px 8px;
        padding: 8px 10px;
        transition: background-color 120ms ease;
    }
    .device-list row:hover {
        background-color: #222832;
    }
    .device-list row:selected {
        background-color: rgba(0, 151, 167, 0.22);
        border: 1px solid #0097a7;
    }
    .device-name {
        font-weight: 700;
        font-size: 12.5px;
        color: #eef3f8;
    }
    .device-title-lg {
        font-weight: 700;
        font-size: 14.5px;
        color: #f0f6fc;
    }
    .sidebar-check {
        font-size: 12px;
        color: #b7c3d3;
    }
    .device-sub {
        font-size: 11px;
        color: #8b96a6;
    }
    .device-disabled {
        opacity: 0.52;
    }
    .pill {
        background-color: #252c36;
        border: 1px solid #353f4d;
        border-radius: 10px;
        padding: 2px 8px;
        font-size: 11px;
        font-weight: 600;
        color: #b7c3d3;
    }
    .pill-accent {
        background-color: rgba(0, 172, 193, 0.16);
        border: 1px solid rgba(0, 172, 193, 0.55);
        color: #4dd0e1;
    }
    .pill-saved {
        background-color: rgba(46, 160, 67, 0.18);
        border: 1px solid rgba(63, 185, 80, 0.5);
        color: #56d364;
    }
    .card {
        background-color: #222730;
        border: 1px solid #2f3744;
        border-radius: 10px;
        padding: 14px 16px;
    }
    .card-title {
        font-size: 13px;
        font-weight: 700;
        color: #d6e0eb;
    }
    .section-hint {
        font-size: 11.5px;
        color: #8b96a6;
    }
    .value-badge {
        font-family: monospace;
        font-size: 13px;
        font-weight: 700;
        color: #4dd0e1;
        background-color: #161b22;
        border: 1px solid #2f3b49;
        border-radius: 6px;
        padding: 3px 9px;
    }
    .preset-btn {
        font-size: 11.5px;
        padding: 4px 10px;
        border-radius: 6px;
        background-color: #29303b;
        border: 1px solid #384252;
        color: #cfd8e3;
    }
    .preset-btn:hover {
        background-color: #323b49;
        border-color: #0097a7;
    }
    .seg-btn {
        padding: 6px 14px;
        font-weight: 600;
        font-size: 12px;
        background-color: #29303b;
        border: 1px solid #384252;
        color: #c5d0de;
    }
    .seg-btn:checked {
        background-color: #00838f;
        border-color: #00acc1;
        color: #ffffff;
    }
    .primary-btn {
        background-color: #00838f;
        background-image: none;
        border: 1px solid #00acc1;
        color: #ffffff;
        font-weight: 700;
        border-radius: 7px;
        padding: 6px 14px;
    }
    .primary-btn:hover {
        background-color: #0097a7;
    }
    .subtle-btn {
        background-color: #282f3a;
        background-image: none;
        border: 1px solid #394352;
        color: #d6e0eb;
        border-radius: 7px;
        padding: 6px 12px;
    }
    .subtle-btn:hover {
        background-color: #323b49;
    }
    .footer-bar {
        background-color: #161a20;
        border-top: 1px solid #2b323d;
        padding: 10px 14px;
    }
    .status-label {
        font-size: 12px;
        color: #8ad8e3;
    }
    scale trough {
        min-height: 6px;
        border-radius: 4px;
        background-color: #14181e;
    }
    scale highlight {
        background-color: #00acc1;
        border-radius: 4px;
    }
    scale slider {
        min-width: 16px;
        min-height: 16px;
        border-radius: 50%;
        background-color: #e6f7f9;
        border: 2px solid #00acc1;
    }
    """

    class TestPad(Gtk.DrawingArea):
        """Interactive mini test pad to feel pointer sensitivity & precision."""

        def __init__(self) -> None:
            super().__init__()
            self.set_size_request(-1, 118)
            self.add_events(
                Gdk.EventMask.POINTER_MOTION_MASK
                | Gdk.EventMask.BUTTON_PRESS_MASK
                | Gdk.EventMask.LEAVE_NOTIFY_MASK
            )
            self._cursor: tuple[float, float] | None = None
            self._last_pos: tuple[float, float, float] | None = None
            self._speed_px_s: float = 0.0
            self._trail: list[tuple[float, float]] = []
            self._target: tuple[float, float] | None = None
            self._target_radius = 12.0
            self._hits = 0

            self.connect("draw", self._on_draw)
            self.connect("motion-notify-event", self._on_motion)
            self.connect("button-press-event", self._on_click)
            self.connect("leave-notify-event", self._on_leave)

        def _spawn_target(self, w: int, h: int) -> None:
            margin = 26
            if w <= margin * 2 or h <= margin * 2:
                return
            self._target = (
                random.uniform(margin, w - margin),
                random.uniform(margin, h - margin),
            )

        def _on_motion(self, _widget: Gtk.Widget, event: Gdk.EventMotion) -> bool:
            now = time.monotonic()
            x, y = event.x, event.y
            self._cursor = (x, y)
            self._trail.append((x, y))
            if len(self._trail) > 18:
                self._trail.pop(0)
            if self._last_pos is not None:
                lx, ly, lt = self._last_pos
                dt = max(now - lt, 1e-4)
                dist = math.hypot(x - lx, y - ly)
                inst_speed = dist / dt
                self._speed_px_s = 0.65 * self._speed_px_s + 0.35 * inst_speed
            self._last_pos = (x, y, now)
            self.queue_draw()
            return False

        def _on_leave(self, _widget: Gtk.Widget, _event: Gdk.EventCrossing) -> bool:
            self._cursor = None
            self._last_pos = None
            self._speed_px_s = 0.0
            self._trail.clear()
            self.queue_draw()
            return False

        def _on_click(self, _widget: Gtk.Widget, event: Gdk.EventButton) -> bool:
            if event.button != 1:
                return False
            alloc = self.get_allocation()
            if self._target is None:
                self._spawn_target(alloc.width, alloc.height)
            else:
                tx, ty = self._target
                if math.hypot(event.x - tx, event.y - ty) <= self._target_radius + 4:
                    self._hits += 1
                    self._spawn_target(alloc.width, alloc.height)
            self.queue_draw()
            return True

        def _on_draw(self, _widget: Gtk.Widget, cr: Any) -> bool:
            alloc = self.get_allocation()
            w, h = alloc.width, alloc.height
            if self._target is None and w > 60 and h > 60:
                self._spawn_target(w, h)

            cr.set_source_rgb(0.086, 0.106, 0.133)
            cr.rectangle(0, 0, w, h)
            cr.fill()

            cr.set_source_rgba(0.25, 0.31, 0.38, 0.30)
            cr.set_line_width(1.0)
            step = 24
            for gx in range(step, w, step):
                cr.move_to(gx + 0.5, 0)
                cr.line_to(gx + 0.5, h)
            for gy in range(step, h, step):
                cr.move_to(0, gy + 0.5)
                cr.line_to(w, gy + 0.5)
            cr.stroke()

            cr.set_source_rgba(0.22, 0.28, 0.35, 0.9)
            cr.rectangle(0.5, 0.5, w - 1, h - 1)
            cr.stroke()

            if len(self._trail) >= 2:
                n = len(self._trail)
                for i in range(1, n):
                    alpha = (i / n) * 0.65
                    cr.set_source_rgba(0.0, 0.72, 0.80, alpha)
                    cr.set_line_width(1.2 + (i / n) * 2.0)
                    cr.move_to(*self._trail[i - 1])
                    cr.line_to(*self._trail[i])
                    cr.stroke()

            if self._target is not None:
                tx, ty = self._target
                cr.set_source_rgba(0.0, 0.67, 0.76, 0.22)
                cr.arc(tx, ty, self._target_radius + 4, 0, 2 * math.pi)
                cr.fill()
                cr.set_source_rgba(0.30, 0.82, 0.88, 0.95)
                cr.set_line_width(1.8)
                cr.arc(tx, ty, self._target_radius, 0, 2 * math.pi)
                cr.stroke()
                cr.set_source_rgba(0.30, 0.82, 0.88, 0.95)
                cr.arc(tx, ty, 2.5, 0, 2 * math.pi)
                cr.fill()

            if self._cursor is not None:
                cx, cy = self._cursor
                cr.set_source_rgba(0.90, 0.95, 0.98, 0.22)
                cr.set_line_width(1.0)
                cr.move_to(cx, 0)
                cr.line_to(cx, h)
                cr.move_to(0, cy)
                cr.line_to(w, cy)
                cr.stroke()

            cr.select_font_face("Sans", 0, 0)
            cr.set_font_size(11.0)
            cr.set_source_rgba(0.60, 0.67, 0.76, 0.92)
            cr.move_to(10, 18)
            cr.show_text("Mueve el mouse aquí y haz clic en los círculos para probar precisión")

            hud_right = f"{int(self._speed_px_s):4d} px/s   |   Aciertos: {self._hits}"
            ext = cr.text_extents(hud_right)
            cr.set_source_rgba(0.30, 0.82, 0.88, 0.95)
            cr.move_to(w - ext.x_advance - 14, h - 10)
            cr.show_text(hud_right)
            return False

    class MouseSpeedWindow(Gtk.Window):
        def __init__(self) -> None:
            super().__init__(title="Mouse Speed")
            self.set_default_size(910, 775)
            self.set_size_request(760, 560)
            self.set_position(Gtk.WindowPosition.CENTER)
            self.set_icon_name("input-mouse")

            self._devices: list[PointerDevice] = []
            self._selected_id: int | None = None
            self._updating_ui = False
            self._include_auxiliary = False
            self._cfg = load_config()
            self._pending_timers: dict[str, int] = {}
            self._pending_callbacks: dict[str, Any] = {}
            self._status_clear_id: int | None = None
            self._udev_stop = threading.Event()
            self._udev_proc: subprocess.Popen[str] | None = None

            self._apply_css()
            self._build_ui()
            self._connect_shortcuts()
            self._start_hotplug_monitor()
            self.connect("destroy", self._on_destroy)

        def _apply_css(self) -> None:
            provider = Gtk.CssProvider()
            provider.load_from_data(CSS)
            Gtk.StyleContext.add_provider_for_screen(
                Gdk.Screen.get_default(),
                provider,
                Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
            )

        def _build_ui(self) -> None:
            hb = Gtk.HeaderBar()
            hb.set_show_close_button(True)
            hb.set_title("Mouse Speed")
            hb.set_subtitle("Sensibilidad y aceleración de dispositivos X11")
            self.set_titlebar(hb)

            btn_refresh = Gtk.Button()
            btn_refresh.set_tooltip_text("Actualizar lista de dispositivos (F5)")
            btn_refresh.set_image(
                Gtk.Image.new_from_icon_name("view-refresh-symbolic", Gtk.IconSize.BUTTON)
            )
            btn_refresh.get_style_context().add_class("subtle-btn")
            btn_refresh.connect("clicked", lambda *_: self.refresh_devices(show_toast=True))
            hb.pack_start(btn_refresh)

            root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            self.add(root)

            body = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
            root.pack_start(body, True, True, 0)

            # --- Left Sidebar ---
            sidebar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            sidebar.set_size_request(295, -1)
            sidebar.get_style_context().add_class("sidebar")
            body.pack_start(sidebar, False, False, 0)

            sb_head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            sb_head.set_margin_top(12)
            sb_head.set_margin_start(14)
            sb_head.set_margin_end(12)
            sb_head.set_margin_bottom(4)
            lbl_sb = Gtk.Label(label="DISPOSITIVOS CONECTADOS")
            lbl_sb.set_xalign(0)
            lbl_sb.get_style_context().add_class("sidebar-title")
            sb_head.pack_start(lbl_sb, True, True, 0)

            self._count_pill = Gtk.Label(label="0")
            self._count_pill.get_style_context().add_class("pill")
            sb_head.pack_end(self._count_pill, False, False, 0)
            sidebar.pack_start(sb_head, False, False, 0)

            sb_scroll = Gtk.ScrolledWindow()
            sb_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            self._listbox = Gtk.ListBox()
            self._listbox.set_selection_mode(Gtk.SelectionMode.SINGLE)
            self._listbox.get_style_context().add_class("device-list")
            self._listbox.connect("row-selected", self._on_row_selected)
            sb_scroll.add(self._listbox)
            sidebar.pack_start(sb_scroll, True, True, 0)

            sb_foot = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            sb_foot.set_margin_start(12)
            sb_foot.set_margin_end(12)
            sb_foot.set_margin_top(6)
            sb_foot.set_margin_bottom(10)

            self._chk_aux = Gtk.CheckButton(label="Mostrar interfaces auxiliares")
            self._chk_aux.get_style_context().add_class("sidebar-check")
            self._chk_aux.set_tooltip_text(
                "Incluye sub-dispositivos sin control de velocidad (ej. teclas de mouse)"
            )
            self._chk_aux.connect("toggled", self._on_toggle_aux)
            sb_foot.pack_start(self._chk_aux, False, False, 0)

            lbl_hotplug = Gtk.Label(label="Detección automática USB activa")
            lbl_hotplug.set_xalign(0)
            lbl_hotplug.get_style_context().add_class("section-hint")
            sb_foot.pack_start(lbl_hotplug, False, False, 0)
            sidebar.pack_end(sb_foot, False, False, 0)

            # --- Right Detail Panel ---
            detail_scroll = Gtk.ScrolledWindow()
            detail_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            body.pack_start(detail_scroll, True, True, 0)

            self._detail_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
            self._detail_box.set_margin_top(14)
            self._detail_box.set_margin_bottom(14)
            self._detail_box.set_margin_start(16)
            self._detail_box.set_margin_end(16)
            detail_scroll.add(self._detail_box)

            self._empty_label = Gtk.Label(
                label="No se detectaron mouses conectados.\nConecta un mouse o presiona Actualizar."
            )
            self._empty_label.set_justify(Gtk.Justification.CENTER)
            self._empty_label.set_margin_top(60)
            self._empty_label.set_no_show_all(True)
            self._detail_box.pack_start(self._empty_label, True, True, 0)

            self._content_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
            self._detail_box.pack_start(self._content_box, True, True, 0)

            # Header Card
            hdr_card = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
            hdr_card.get_style_context().add_class("card")
            self._content_box.pack_start(hdr_card, False, False, 0)

            self._dev_icon = Gtk.Image.new_from_icon_name("input-mouse", Gtk.IconSize.DIALOG)
            hdr_card.pack_start(self._dev_icon, False, False, 0)

            hdr_info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
            self._dev_title = Gtk.Label(label="")
            self._dev_title.set_xalign(0)
            self._dev_title.set_ellipsize(Pango.EllipsizeMode.END)
            self._dev_title.get_style_context().add_class("device-title-lg")
            hdr_info.pack_start(self._dev_title, False, False, 0)

            self._tags_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            hdr_info.pack_start(self._tags_box, False, False, 0)
            hdr_card.pack_start(hdr_info, True, True, 0)

            en_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            en_box.set_valign(Gtk.Align.CENTER)
            lbl_en = Gtk.Label(label="Activo")
            lbl_en.get_style_context().add_class("section-hint")
            self._sw_enabled = Gtk.Switch()
            self._sw_enabled.connect("state-set", self._on_enabled_toggled)
            en_box.pack_start(lbl_en, False, False, 0)
            en_box.pack_start(self._sw_enabled, False, False, 0)
            hdr_card.pack_end(en_box, False, False, 0)

            # Card 1: Speed & Acceleration
            self._speed_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
            self._speed_card.get_style_context().add_class("card")
            self._content_box.pack_start(self._speed_card, False, False, 0)

            self._profile_section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            prof_top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            lbl_prof = Gtk.Label(label="Perfil de aceleración")
            lbl_prof.set_xalign(0)
            lbl_prof.get_style_context().add_class("card-title")
            prof_top.pack_start(lbl_prof, True, True, 0)

            seg_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
            seg_box.get_style_context().add_class("linked")
            self._btn_flat = Gtk.RadioButton.new_with_label(None, "Plana (Sin aceleración)")
            self._btn_flat.set_mode(False)
            self._btn_flat.get_style_context().add_class("seg-btn")
            self._btn_flat.connect("toggled", self._on_profile_toggled, "flat")

            self._btn_adaptive = Gtk.RadioButton.new_with_label_from_widget(
                self._btn_flat, "Adaptativa (Normal)"
            )
            self._btn_adaptive.set_mode(False)
            self._btn_adaptive.get_style_context().add_class("seg-btn")
            self._btn_adaptive.connect("toggled", self._on_profile_toggled, "adaptive")

            seg_box.pack_start(self._btn_flat, False, False, 0)
            seg_box.pack_start(self._btn_adaptive, False, False, 0)
            prof_top.pack_end(seg_box, False, False, 0)
            self._profile_section.pack_start(prof_top, False, False, 0)

            self._profile_hint = Gtk.Label(label="")
            self._profile_hint.set_xalign(0)
            self._profile_hint.get_style_context().add_class("section-hint")
            self._profile_section.pack_start(self._profile_hint, False, False, 0)
            self._speed_card.pack_start(self._profile_section, False, False, 0)

            self._speed_card.pack_start(Gtk.Separator(), False, False, 0)

            # Accel Speed Slider
            self._accel_section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            acc_top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            lbl_acc = Gtk.Label(label="Velocidad del puntero (libinput)")
            lbl_acc.set_xalign(0)
            lbl_acc.get_style_context().add_class("card-title")
            acc_top.pack_start(lbl_acc, True, True, 0)

            btn_minus = Gtk.Button(label="−")
            btn_minus.set_tooltip_text("Reducir 0.05")
            btn_minus.get_style_context().add_class("preset-btn")
            btn_minus.connect("clicked", lambda *_: self._nudge_accel(-0.05))

            self._accel_val_lbl = Gtk.Label(label="0.00")
            self._accel_val_lbl.set_width_chars(6)
            self._accel_val_lbl.get_style_context().add_class("value-badge")

            btn_plus = Gtk.Button(label="+")
            btn_plus.set_tooltip_text("Aumentar 0.05")
            btn_plus.get_style_context().add_class("preset-btn")
            btn_plus.connect("clicked", lambda *_: self._nudge_accel(0.05))

            acc_top.pack_end(btn_plus, False, False, 0)
            acc_top.pack_end(self._accel_val_lbl, False, False, 0)
            acc_top.pack_end(btn_minus, False, False, 0)
            self._accel_section.pack_start(acc_top, False, False, 0)

            self._accel_adj = Gtk.Adjustment(
                value=0.0, lower=-1.0, upper=1.0, step_increment=0.01, page_increment=0.10
            )
            self._accel_scale = Gtk.Scale(
                orientation=Gtk.Orientation.HORIZONTAL, adjustment=self._accel_adj
            )
            self._accel_scale.set_draw_value(False)
            self._accel_scale.set_digits(2)
            for mark, txt in [
                (-1.0, "-1.0"),
                (-0.5, "-0.5"),
                (0.0, "0.0"),
                (0.5, "+0.5"),
                (1.0, "+1.0"),
            ]:
                self._accel_scale.add_mark(mark, Gtk.PositionType.BOTTOM, txt)
            self._accel_scale.connect("value-changed", self._on_accel_changed)
            self._accel_section.pack_start(self._accel_scale, False, False, 0)

            presets = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            presets.set_margin_top(2)
            for label, val in [
                ("Muy lento (-0.80)", -0.80),
                ("Lento (-0.50)", -0.50),
                ("Suave (-0.25)", -0.25),
                ("Normal (0.00)", 0.00),
                ("Rápido (+0.45)", 0.45),
            ]:
                b = Gtk.Button(label=label)
                b.get_style_context().add_class("preset-btn")
                b.connect("clicked", lambda _w, v=val: self._accel_adj.set_value(v))
                presets.pack_start(b, True, True, 0)
            self._accel_section.pack_start(presets, False, False, 0)
            self._speed_card.pack_start(self._accel_section, False, False, 0)

            self._speed_card.pack_start(Gtk.Separator(), False, False, 0)

            # Matrix Multiplier Slider
            self._matrix_section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            mat_top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            lbl_mat = Gtk.Label(label="Multiplicador extra de sensibilidad (Matriz)")
            lbl_mat.set_xalign(0)
            lbl_mat.get_style_context().add_class("card-title")
            mat_top.pack_start(lbl_mat, True, True, 0)

            btn_mat_reset = Gtk.Button(label="Reset")
            btn_mat_reset.set_tooltip_text("Restablecer multiplicador a 1.00x")
            btn_mat_reset.get_style_context().add_class("preset-btn")
            btn_mat_reset.connect("clicked", lambda *_: self._matrix_adj.set_value(1.0))

            self._matrix_val_lbl = Gtk.Label(label="1.00x")
            self._matrix_val_lbl.set_width_chars(6)
            self._matrix_val_lbl.get_style_context().add_class("value-badge")

            mat_top.pack_end(btn_mat_reset, False, False, 0)
            mat_top.pack_end(self._matrix_val_lbl, False, False, 0)
            self._matrix_section.pack_start(mat_top, False, False, 0)

            self._matrix_adj = Gtk.Adjustment(
                value=1.0, lower=0.15, upper=3.00, step_increment=0.05, page_increment=0.25
            )
            self._matrix_scale = Gtk.Scale(
                orientation=Gtk.Orientation.HORIZONTAL, adjustment=self._matrix_adj
            )
            self._matrix_scale.set_draw_value(False)
            self._matrix_scale.set_digits(2)
            for mark, txt in [
                (0.15, "0.15x"),
                (0.50, "0.50x"),
                (1.00, "1.00x"),
                (2.00, "2.00x"),
                (3.00, "3.00x"),
            ]:
                self._matrix_scale.add_mark(mark, Gtk.PositionType.BOTTOM, txt)
            self._matrix_scale.connect("value-changed", self._on_matrix_changed)
            self._matrix_section.pack_start(self._matrix_scale, False, False, 0)

            lbl_mat_hint = Gtk.Label(
                label="Útil si tu mouse tiene DPI muy alto y -1.00 en libinput todavía se siente rápido (o para aumentarlo más allá de +1.00)."
            )
            lbl_mat_hint.set_xalign(0)
            lbl_mat_hint.set_line_wrap(True)
            lbl_mat_hint.get_style_context().add_class("section-hint")
            self._matrix_section.pack_start(lbl_mat_hint, False, False, 0)
            self._speed_card.pack_start(self._matrix_section, False, False, 0)

            # Card 2: Interactive Test Pad
            pad_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            pad_card.get_style_context().add_class("card")
            lbl_pad = Gtk.Label(label="Zona de prueba rápida")
            lbl_pad.set_xalign(0)
            lbl_pad.get_style_context().add_class("card-title")
            pad_card.pack_start(lbl_pad, False, False, 0)
            self._test_pad = TestPad()
            pad_card.pack_start(self._test_pad, False, False, 0)
            self._content_box.pack_start(pad_card, False, False, 0)

            # Card 3: Extra Options (collapsible)
            self._extra_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
            self._extra_card.get_style_context().add_class("card")
            extra_expander = Gtk.Expander(
                label="Opciones adicionales (Scroll natural, modo zurdo, velocidad de scroll)"
            )
            extra_expander.set_expanded(False)
            extra_expander.get_style_context().add_class("card-title")
            self._extra_card.pack_start(extra_expander, False, False, 0)

            extra_inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            extra_inner.set_margin_top(10)
            extra_expander.add(extra_inner)

            self._row_natural = self._make_switch_row(
                "Scroll natural (invertido)",
                "Invierte la dirección de la rueda o desplazamiento",
                self._on_natural_toggled,
            )
            self._sw_natural = self._row_natural[1]
            extra_inner.pack_start(self._row_natural[0], False, False, 0)

            self._row_left = self._make_switch_row(
                "Modo zurdo",
                "Intercambia botón izquierdo y derecho",
                self._on_left_handed_toggled,
            )
            self._sw_left = self._row_left[1]
            extra_inner.pack_start(self._row_left[0], False, False, 0)

            self._scroll_dist_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            sd_top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            lbl_sd = Gtk.Label(label="Distancia de scroll (menor = scroll más rápido)")
            lbl_sd.set_xalign(0)
            lbl_sd.get_style_context().add_class("section-hint")
            self._sd_val_lbl = Gtk.Label(label="15 px")
            self._sd_val_lbl.get_style_context().add_class("value-badge")
            sd_top.pack_start(lbl_sd, True, True, 0)
            sd_top.pack_end(self._sd_val_lbl, False, False, 0)
            self._scroll_dist_box.pack_start(sd_top, False, False, 0)

            self._sd_adj = Gtk.Adjustment(
                value=15, lower=10, upper=50, step_increment=1, page_increment=5
            )
            self._sd_scale = Gtk.Scale(
                orientation=Gtk.Orientation.HORIZONTAL, adjustment=self._sd_adj
            )
            self._sd_scale.set_draw_value(False)
            self._sd_scale.set_digits(0)
            self._sd_scale.connect("value-changed", self._on_scroll_dist_changed)
            self._scroll_dist_box.pack_start(self._sd_scale, False, False, 0)
            extra_inner.pack_start(self._scroll_dist_box, False, False, 0)

            self._content_box.pack_start(self._extra_card, False, False, 0)

            # --- Footer Action Bar ---
            footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            footer.get_style_context().add_class("footer-bar")
            root.pack_end(footer, False, False, 0)

            auto_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            self._sw_autostart = Gtk.Switch()
            self._sw_autostart.set_active(is_autostart_enabled())
            self._sw_autostart.connect("state-set", self._on_autostart_toggled)
            lbl_auto = Gtk.Label(label="Auto-aplicar al iniciar y reconectar")
            lbl_auto.set_tooltip_text(
                "Aplica tus perfiles guardados al iniciar sesión en bspwm y al reconectar un mouse USB"
            )
            lbl_auto.get_style_context().add_class("section-hint")
            auto_box.pack_start(self._sw_autostart, False, False, 0)
            auto_box.pack_start(lbl_auto, False, False, 0)
            footer.pack_start(auto_box, False, False, 0)

            self._status_lbl = Gtk.Label(label="")
            self._status_lbl.set_ellipsize(Pango.EllipsizeMode.END)
            self._status_lbl.get_style_context().add_class("status-label")
            footer.pack_start(self._status_lbl, True, True, 6)

            self._btn_reset = Gtk.Button(label="Restaurar")
            self._btn_reset.set_tooltip_text("Restaurar valores de fábrica para este dispositivo")
            self._btn_reset.get_style_context().add_class("subtle-btn")
            self._btn_reset.connect("clicked", self._on_reset_clicked)
            footer.pack_end(self._btn_reset, False, False, 0)

            self._btn_save = Gtk.Button(label="Guardar perfil")
            self._btn_save.set_tooltip_text("Guardar configuración actual para este mouse (Ctrl+S)")
            self._btn_save.get_style_context().add_class("primary-btn")
            self._btn_save.connect("clicked", self._on_save_clicked)
            footer.pack_end(self._btn_save, False, False, 0)

        def _make_switch_row(
            self, title: str, subtitle: str, callback: Any
        ) -> tuple[Gtk.Box, Gtk.Switch]:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            l1 = Gtk.Label(label=title)
            l1.set_xalign(0)
            l2 = Gtk.Label(label=subtitle)
            l2.set_xalign(0)
            l2.get_style_context().add_class("section-hint")
            vbox.pack_start(l1, False, False, 0)
            vbox.pack_start(l2, False, False, 0)
            sw = Gtk.Switch()
            sw.set_valign(Gtk.Align.CENTER)
            sw.connect("state-set", callback)
            row.pack_start(vbox, True, True, 0)
            row.pack_end(sw, False, False, 0)
            return row, sw

        def _connect_shortcuts(self) -> None:
            accel = Gtk.AccelGroup()
            self.add_accel_group(accel)

            def _bind(spec: str, fn: Any) -> None:
                key, mod = Gtk.accelerator_parse(spec)
                accel.connect(key, mod, Gtk.AccelFlags.VISIBLE, lambda *_: (fn(), True)[1])

            _bind("<Control>s", lambda: self._on_save_clicked(None))
            _bind("<Control>r", lambda: self.refresh_devices(show_toast=True))
            _bind("F5", lambda: self.refresh_devices(show_toast=True))
            _bind("<Control>q", self.close)

        def _set_status(self, message: str, duration_ms: int = 3800) -> None:
            self._status_lbl.set_text(message)
            if self._status_clear_id is not None:
                GLib.source_remove(self._status_clear_id)
                self._status_clear_id = None
            if message and duration_ms > 0:
                self._status_clear_id = GLib.timeout_add(duration_ms, self._clear_status)

        def _clear_status(self) -> bool:
            self._status_lbl.set_text("")
            self._status_clear_id = None
            return False

        def _current_device(self) -> PointerDevice | None:
            if self._selected_id is None:
                return None
            for d in self._devices:
                if d.device_id == self._selected_id:
                    return d
            return None

        def _debounce(self, key: str, delay_ms: int, fn: Any) -> None:
            old_id = self._pending_timers.pop(key, None)
            if old_id is not None:
                GLib.source_remove(old_id)
            self._pending_callbacks[key] = fn

            def _run() -> bool:
                self._pending_timers.pop(key, None)
                cb = self._pending_callbacks.pop(key, None)
                if cb is not None:
                    cb()
                return False

            self._pending_timers[key] = GLib.timeout_add(delay_ms, _run)

        def _flush_pending(self, keys: tuple[str, ...] = ("accel", "matrix", "scroll_dist")) -> None:
            for key in keys:
                tid = self._pending_timers.pop(key, None)
                if tid is not None:
                    GLib.source_remove(tid)
                cb = self._pending_callbacks.pop(key, None)
                if cb is not None:
                    cb()

        def _cancel_pending(self, keys: tuple[str, ...] = ("accel", "matrix", "scroll_dist")) -> None:
            for key in keys:
                tid = self._pending_timers.pop(key, None)
                if tid is not None:
                    GLib.source_remove(tid)
                self._pending_callbacks.pop(key, None)

        def _start_hotplug_monitor(self) -> None:
            if not shutil.which("udevadm"):
                return

            def _worker() -> None:
                try:
                    proc = subprocess.Popen(
                        ["udevadm", "monitor", "--udev", "--subsystem-match=input"],
                        stdout=subprocess.PIPE,
                        stderr=subprocess.DEVNULL,
                        text=True,
                        bufsize=1,
                    )
                    self._udev_proc = proc
                    assert proc.stdout is not None
                    for line in proc.stdout:
                        if self._udev_stop.is_set():
                            break
                        if (" add " in line or " remove " in line) and (
                            "/event" in line or "/mouse" in line
                        ):
                            GLib.idle_add(self._schedule_hotplug_refresh)
                except OSError:
                    pass

            t = threading.Thread(target=_worker, daemon=True)
            t.start()

        def _schedule_hotplug_refresh(self) -> bool:
            self._debounce(
                "hotplug",
                700,
                lambda: self.refresh_devices(show_toast=True, toast_msg="Dispositivos actualizados"),
            )
            return False

        def _on_destroy(self, *_args: Any) -> None:
            self._flush_pending()
            self._cancel_pending(("hotplug",))
            self._udev_stop.set()
            if self._udev_proc is not None:
                try:
                    self._udev_proc.terminate()
                except OSError:
                    pass
            Gtk.main_quit()

        def refresh_devices(self, show_toast: bool = False, toast_msg: str = "") -> None:
            prev_id = self._selected_id
            self._cfg = load_config()
            self._devices = list_pointer_devices(include_auxiliary=self._include_auxiliary)
            self._count_pill.set_text(str(len(self._devices)))

            for child in self._listbox.get_children():
                self._listbox.remove(child)

            target_row: Gtk.ListBoxRow | None = None
            for dev in self._devices:
                row = self._build_device_row(dev)
                self._listbox.add(row)
                if prev_id is not None and dev.device_id == prev_id:
                    target_row = row

            self._listbox.show_all()

            if not self._devices:
                self._selected_id = None
                self._content_box.hide()
                self._empty_label.show()
                self._btn_save.set_sensitive(False)
                self._btn_reset.set_sensitive(False)
            else:
                self._empty_label.hide()
                self._content_box.show()
                self._btn_save.set_sensitive(True)
                self._btn_reset.set_sensitive(True)
                if target_row is None:
                    target_row = self._listbox.get_row_at_index(0)
                if target_row is not None:
                    self._listbox.select_row(target_row)

            if show_toast:
                self._set_status(toast_msg or f"{len(self._devices)} dispositivos detectados")

        def _build_device_row(self, dev: PointerDevice) -> Gtk.ListBoxRow:
            row = Gtk.ListBoxRow()
            row._device_id = dev.device_id  # type: ignore[attr-defined]
            if not dev.enabled:
                row.get_style_context().add_class("device-disabled")

            hbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            icon_name = "input-touchpad" if dev.is_touchpad else "input-mouse"
            icon = Gtk.Image.new_from_icon_name(icon_name, Gtk.IconSize.LARGE_TOOLBAR)
            hbox.pack_start(icon, False, False, 0)

            vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            lbl_name = Gtk.Label(label=dev.name)
            lbl_name.set_xalign(0)
            lbl_name.set_ellipsize(Pango.EllipsizeMode.END)
            lbl_name.get_style_context().add_class("device-name")
            vbox.pack_start(lbl_name, False, False, 0)

            meta_parts = [dev.kind_label]
            if dev.bus_type:
                meta_parts.append(dev.bus_type)
            meta_parts.append(f"ID {dev.device_id}")
            if not dev.enabled:
                meta_parts.append("Desactivado")
            lbl_sub = Gtk.Label(label=" · ".join(meta_parts))
            lbl_sub.set_xalign(0)
            lbl_sub.set_ellipsize(Pango.EllipsizeMode.END)
            lbl_sub.get_style_context().add_class("device-sub")
            vbox.pack_start(lbl_sub, False, False, 0)
            hbox.pack_start(vbox, True, True, 0)

            right_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
            right_col.set_valign(Gtk.Align.CENTER)
            if dev.has_accel_speed:
                speed_pill = Gtk.Label(label=f"{dev.accel_speed:+.2f}")
                speed_pill.get_style_context().add_class("pill")
                speed_pill.get_style_context().add_class("pill-accent")
                right_col.pack_start(speed_pill, False, False, 0)
            if get_saved_profile(self._cfg, dev) is not None:
                saved_pill = Gtk.Label(label="Guardado")
                saved_pill.get_style_context().add_class("pill")
                saved_pill.get_style_context().add_class("pill-saved")
                right_col.pack_start(saved_pill, False, False, 0)
            hbox.pack_end(right_col, False, False, 0)

            row.add(hbox)
            return row

        def _update_sidebar_row_badges(self, dev: PointerDevice) -> None:
            for row in self._listbox.get_children():
                if getattr(row, "_device_id", None) == dev.device_id:
                    idx = row.get_index()
                    was_selected = row == self._listbox.get_selected_row()
                    self._listbox.remove(row)
                    new_row = self._build_device_row(dev)
                    new_row.show_all()
                    self._listbox.insert(new_row, idx)
                    if was_selected:
                        self._updating_ui = True
                        self._listbox.select_row(new_row)
                        self._updating_ui = False
                    break

        def _on_row_selected(self, _lb: Gtk.ListBox, row: Gtk.ListBoxRow | None) -> None:
            if row is None or self._updating_ui:
                return
            self._flush_pending()
            dev_id = getattr(row, "_device_id", None)
            self._selected_id = dev_id
            dev = self._current_device()
            if dev is not None:
                self._populate_detail(dev)

        def _populate_detail(self, dev: PointerDevice) -> None:
            self._updating_ui = True
            try:
                self._dev_icon.set_from_icon_name(
                    "input-touchpad" if dev.is_touchpad else "input-mouse", Gtk.IconSize.DIALOG
                )
                self._dev_title.set_text(dev.name)

                for ch in self._tags_box.get_children():
                    self._tags_box.remove(ch)

                tags: list[tuple[str, str]] = [(dev.kind_label, "pill-accent")]
                if dev.bus_type:
                    tags.append((dev.bus_type, ""))
                tags.append((f"ID {dev.device_id}", ""))
                if dev.device_node:
                    tags.append((Path(dev.device_node).name, ""))
                if dev.product_id_hex:
                    tags.append((dev.product_id_hex, ""))
                if get_saved_profile(self._cfg, dev) is not None:
                    tags.append(("Perfil guardado", "pill-saved"))

                for text, extra_cls in tags:
                    lbl = Gtk.Label(label=text)
                    lbl.get_style_context().add_class("pill")
                    if extra_cls:
                        lbl.get_style_context().add_class(extra_cls)
                    self._tags_box.pack_start(lbl, False, False, 0)
                self._tags_box.show_all()

                self._sw_enabled.set_active(dev.enabled)

                can_profile = dev.supports_flat or dev.supports_adaptive
                self._profile_section.set_visible(can_profile)
                if can_profile:
                    self._btn_flat.set_sensitive(dev.supports_flat)
                    self._btn_adaptive.set_sensitive(dev.supports_adaptive)
                    if dev.current_accel_profile == "flat":
                        self._btn_flat.set_active(True)
                    else:
                        self._btn_adaptive.set_active(True)
                    self._update_profile_hint(dev.current_accel_profile)

                self._accel_section.set_visible(dev.has_accel_speed)
                if dev.has_accel_speed:
                    self._accel_adj.set_value(dev.accel_speed)
                    self._accel_val_lbl.set_text(f"{dev.accel_speed:+.2f}")

                show_matrix = dev.has_matrix and dev.matrix_is_simple
                self._matrix_section.set_visible(show_matrix)
                if show_matrix:
                    self._matrix_adj.set_value(dev.matrix_scale)
                    self._matrix_val_lbl.set_text(f"{dev.matrix_scale:.2f}x")

                self._speed_card.set_visible(can_profile or dev.has_accel_speed or show_matrix)

                self._row_natural[0].set_visible(dev.has_natural_scrolling)
                if dev.has_natural_scrolling:
                    self._sw_natural.set_active(dev.natural_scrolling)

                self._row_left[0].set_visible(dev.has_left_handed)
                if dev.has_left_handed:
                    self._sw_left.set_active(dev.left_handed)

                self._scroll_dist_box.set_visible(dev.has_scroll_distance)
                if dev.has_scroll_distance:
                    self._sd_adj.set_value(dev.scroll_distance)
                    self._sd_val_lbl.set_text(f"{dev.scroll_distance} px")

                self._extra_card.set_visible(
                    dev.has_natural_scrolling or dev.has_left_handed or dev.has_scroll_distance
                )
            finally:
                self._updating_ui = False

        def _update_profile_hint(self, profile: str) -> None:
            if profile == "flat":
                self._profile_hint.set_text(
                    "Plana: respuesta 1:1 constante sin aceleración (recomendada para precisión y gaming)."
                )
            else:
                self._profile_hint.set_text(
                    "Adaptativa: el cursor recorre más distancia cuando mueves el mouse rápido."
                )

        def _on_toggle_aux(self, btn: Gtk.CheckButton) -> None:
            self._include_auxiliary = btn.get_active()
            self.refresh_devices()

        def _nudge_accel(self, delta: float) -> None:
            val = round(max(-1.0, min(1.0, self._accel_adj.get_value() + delta)), 2)
            self._accel_adj.set_value(val)

        def _on_accel_changed(self, scale: Gtk.Scale) -> None:
            val = round(scale.get_value(), 2)
            self._accel_val_lbl.set_text(f"{val:+.2f}")
            if self._updating_ui:
                return
            dev = self._current_device()
            if dev is None:
                return
            dev.accel_speed = val

            def _apply() -> None:
                if set_accel_speed(dev.device_id, val):
                    self._update_sidebar_row_badges(dev)

            self._debounce("accel", 30, _apply)

        def _on_matrix_changed(self, scale: Gtk.Scale) -> None:
            val = round(scale.get_value(), 2)
            self._matrix_val_lbl.set_text(f"{val:.2f}x")
            if self._updating_ui:
                return
            dev = self._current_device()
            if dev is None:
                return
            dev.matrix_scale = val
            self._debounce("matrix", 35, lambda: set_matrix_scale(dev.device_id, val))

        def _on_profile_toggled(self, btn: Gtk.RadioButton, profile: str) -> None:
            if not btn.get_active() or self._updating_ui:
                return
            dev = self._current_device()
            if dev is None:
                return
            if set_accel_profile(dev, profile):
                n = len(dev.accel_profiles_available)
                dev.accel_profile_enabled = [
                    1 if (profile == "adaptive" and i == 0) or (profile == "flat" and i == 1) else 0
                    for i in range(n)
                ]
                self._update_profile_hint(profile)
                label = "Plana (sin aceleración)" if profile == "flat" else "Adaptativa"
                self._set_status(f"Perfil cambiado a {label}")

        def _on_natural_toggled(self, _sw: Gtk.Switch, state: bool) -> bool:
            if self._updating_ui:
                return False
            dev = self._current_device()
            if dev is not None and set_natural_scrolling(dev.device_id, state):
                dev.natural_scrolling = state
            return False

        def _on_left_handed_toggled(self, _sw: Gtk.Switch, state: bool) -> bool:
            if self._updating_ui:
                return False
            dev = self._current_device()
            if dev is not None and set_left_handed(dev.device_id, state):
                dev.left_handed = state
            return False

        def _on_scroll_dist_changed(self, scale: Gtk.Scale) -> None:
            val = int(round(scale.get_value()))
            self._sd_val_lbl.set_text(f"{val} px")
            if self._updating_ui:
                return
            dev = self._current_device()
            if dev is None:
                return
            dev.scroll_distance = val
            self._debounce("scroll_dist", 35, lambda: set_scroll_distance(dev.device_id, val))

        def _on_enabled_toggled(self, sw: Gtk.Switch, state: bool) -> bool:
            if self._updating_ui:
                return False
            dev = self._current_device()
            if dev is None:
                return False
            if not state:
                other_enabled = sum(
                    1
                    for d in self._devices
                    if d.device_id != dev.device_id and d.enabled and d.has_accel_speed
                )
                if other_enabled == 0:
                    self._set_status("No puedes desactivar el único dispositivo puntero activo")
                    self._updating_ui = True
                    sw.set_active(True)
                    self._updating_ui = False
                    return True
            if set_device_enabled(dev.device_id, state):
                dev.enabled = state
                self._update_sidebar_row_badges(dev)
                self._set_status(f"{dev.name} {'activado' if state else 'desactivado'}")
            return False

        def _on_autostart_toggled(self, sw: Gtk.Switch, state: bool) -> bool:
            ok, msg = set_autostart_enabled(state)
            self._set_status(msg)
            if not ok:
                sw.set_active(not state)
                return True
            return False

        def _on_save_clicked(self, _btn: Gtk.Button | None) -> None:
            self._flush_pending()
            dev = self._current_device()
            if dev is None:
                return
            save_device_profile(dev)
            self._cfg = load_config()
            if self._cfg.get("autostart", True):
                start_watch_daemon()
            self._update_sidebar_row_badges(dev)
            self._populate_detail(dev)
            self._set_status(f"Perfil guardado para {dev.name}")

        def _on_reset_clicked(self, _btn: Gtk.Button) -> None:
            self._cancel_pending()
            dev = self._current_device()
            if dev is None:
                return
            reset_device_defaults(dev)
            delete_device_profile(dev)
            self._cfg = load_config()
            if not self._cfg.get("devices"):
                stop_watch_daemon()
            refreshed = inspect_device(dev.device_id, dev.name)
            if refreshed is not None:
                for i, d in enumerate(self._devices):
                    if d.device_id == dev.device_id:
                        self._devices[i] = refreshed
                        break
                self._update_sidebar_row_badges(refreshed)
                self._populate_detail(refreshed)
            self._set_status(f"Valores de fábrica restaurados para {dev.name}")

    win = MouseSpeedWindow()
    win.show_all()
    win.refresh_devices()

    signal.signal(signal.SIGINT, lambda *_: Gtk.main_quit())
    Gtk.main()
    return 0


# ---------------------------------------------------------------------------
# CLI Interface
# ---------------------------------------------------------------------------


def _find_device_by_query(query: str, devices: list[PointerDevice]) -> PointerDevice | None:
    if query.isdigit():
        target_id = int(query)
        for d in devices:
            if d.device_id == target_id:
                return d
    q_low = query.lower()
    for d in devices:
        if d.name.lower() == q_low:
            return d
    for d in devices:
        if q_low in d.name.lower():
            return d
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="mouse-speed",
        description="Control visual y CLI de sensibilidad para mouses y touchpads en X11 (libinput).",
    )
    parser.add_argument("--list", action="store_true", help="Listar dispositivos punteros conectados")
    parser.add_argument("--all", action="store_true", help="Incluir interfaces auxiliares en --list")
    parser.add_argument("--apply", action="store_true", help="Aplicar perfiles guardados a los dispositivos conectados")
    parser.add_argument("--startup", action="store_true", help="Hook de inicio de sesión bspwm (aplica perfiles y vigila USB si está activo)")
    parser.add_argument("--watch", action="store_true", help="Vigilar conexiones USB y reaplicar perfiles guardados")
    parser.add_argument("--quiet", action="store_true", help="No imprimir salida en modo --watch")
    parser.add_argument("--set", metavar="ID_O_NOMBRE", help="Dispositivo a modificar (ID numérico o parte del nombre)")
    parser.add_argument("--speed", type=float, help="Velocidad libinput (-1.0 a 1.0)")
    parser.add_argument("--profile", choices=["flat", "adaptive"], help="Perfil de aceleración")
    parser.add_argument("--matrix", type=float, help="Multiplicador extra de matriz (0.15 a 3.00)")
    parser.add_argument("--natural-scroll", choices=["on", "off"], help="Activar o desactivar scroll natural")
    parser.add_argument("--left-handed", choices=["on", "off"], help="Activar o desactivar modo zurdo")
    parser.add_argument("--scroll-distance", type=int, help="Distancia de scroll en píxeles (10-50)")
    parser.add_argument("--reset", action="store_true", help="Restaurar valores de fábrica del dispositivo en --set")
    parser.add_argument("--save", action="store_true", help="Guardar la configuración resultante en el perfil")

    args = parser.parse_args(argv)

    if not shutil.which("xinput"):
        print("Error: 'xinput' no está instalado.", file=sys.stderr)
        return 1

    if args.list:
        cfg = load_config()
        devices = list_pointer_devices(include_auxiliary=args.all)
        if not devices:
            print("No se encontraron dispositivos punteros.")
            return 0
        print(f"{'ID':>3}  {'Tipo':<10} {'Bus':<9} {'Vel':>6} {'Perfil':<9} {'Matriz':>7} {'Guard':<5}  Nombre")
        print("-" * 86)
        for d in devices:
            vel = f"{d.accel_speed:+.2f}" if d.has_accel_speed else "  n/a"
            prof = d.current_accel_profile or "n/a"
            mat = f"{d.matrix_scale:.2f}x" if d.has_matrix else "   n/a"
            saved = "si" if get_saved_profile(cfg, d) else "-"
            status = "" if d.enabled else " [DESACTIVADO]"
            print(
                f"{d.device_id:>3}  {d.kind_label:<10} {(d.bus_type or '-'):<9} {vel:>6} "
                f"{prof:<9} {mat:>7} {saved:<5}  {d.name}{status}"
            )
        return 0

    if args.apply:
        count = apply_saved_profiles(verbose=True)
        if count == 0:
            print("No hay perfiles guardados que coincidan con dispositivos conectados.")
        return 0

    if args.startup:
        return run_startup_hook()

    if args.watch:
        return run_watch_daemon(verbose=not args.quiet)

    if args.set:
        devices = list_pointer_devices(include_auxiliary=True)
        dev = _find_device_by_query(args.set, devices)
        if dev is None:
            print(f"Dispositivo no encontrado: {args.set}", file=sys.stderr)
            return 1
        if args.reset:
            reset_device_defaults(dev)
            delete_device_profile(dev)
            print(f"Restaurado a valores de fábrica: {dev.name} (id={dev.device_id})")
            return 0
        if args.profile is not None:
            set_accel_profile(dev, args.profile)
        if args.speed is not None:
            set_accel_speed(dev.device_id, args.speed)
        if args.matrix is not None:
            set_matrix_scale(dev.device_id, args.matrix)
        if args.natural_scroll is not None:
            set_natural_scrolling(dev.device_id, args.natural_scroll == "on")
        if args.left_handed is not None:
            set_left_handed(dev.device_id, args.left_handed == "on")
        if args.scroll_distance is not None:
            set_scroll_distance(dev.device_id, args.scroll_distance)

        updated = inspect_device(dev.device_id, dev.name)
        if updated and args.save:
            save_device_profile(updated)
            if is_autostart_enabled():
                start_watch_daemon()
            print(f"Perfil guardado para: {updated.name}")
        if updated:
            print(
                f"{updated.name} (id={updated.device_id}): "
                f"vel={updated.accel_speed:+.2f}, perfil={updated.current_accel_profile}, "
                f"matriz={updated.matrix_scale:.2f}x"
            )
        return 0

    return launch_gui()


if __name__ == "__main__":
    raise SystemExit(main())
