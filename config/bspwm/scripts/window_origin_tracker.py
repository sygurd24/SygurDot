#!/usr/bin/env python3
"""Window Origin Tracker for bspwm.

Keeps applications (including multi-stage launchers/updaters like Discord, Steam,
Lunar Client, JetBrains, Electron, AppImages, and Flatpaks) on the desktop
where they were originally opened, even if the user switches to another desktop
while a splash/updater window is loading or before the first window maps.

Design guarantees:
- NEVER calls `bspc` while answering an `external_rules_command` request
  (eliminates bspwm single-threaded IPC deadlock).
- Maintains a live in-memory mirror of monitors, desktops, and windows via
  `bspc subscribe`, draining any buffered events before evaluating each rule.
- Uses verified causal links only (no fuzzy cross-app hijacking) and expires
  launch tokens after startup settles so later windows open normally.
- Respects explicit static rules (`desktop=`, `monitor=`, `node=`, `manage=off`).
- Guards against immediate post-map EWMH `_NET_ACTIVE_WINDOW` focus stealing
  for windows placed on an unfocused desktop.
"""

from __future__ import annotations

import argparse
import ctypes
from dataclasses import dataclass, field
import fcntl
import json
import os
from pathlib import Path
import re
import selectors
import signal
import socket
import subprocess
import sys
import time
from typing import Any


SESSION_BOUNDARY_COMMS = frozenset({
    "systemd",
    "init",
    "bspwm",
    "sxhkd",
    "lightdm",
    "login",
    "sshd",
    "dbus-daemon",
    "dbus-broker",
    "rofi",
    "polybar",
    "dunst",
    "picom",
    "xinit",
    "startx",
    "ssh-agent",
    "gnome-keyring-d",
    "polkit-ukui-aut",
    "xdg-desktop-por",
})

GENERIC_WM_CLASSES = frozenset({
    "",
    "dialog",
    "yad",
    "zenity",
    "rofi",
    "pavucontrol",
    "mousespeed",
    "volumeslider",
    "micslider",
    "brightnessslider",
})

EXPLICIT_SPLASH_TITLE_RE = re.compile(
    r"(updater|updating|splash|bootstrap|checking for updates|actualizando)",
    re.IGNORECASE,
)

# Timing parameters (seconds)
TOKEN_PENDING_TTL = 120.0        # Max wait for first window after launch
TOKEN_SPLASH_GRACE_TTL = 45.0    # Max gap after last splash closes -> main window
TOKEN_SETTLE_TTL = 12.0          # Companion windows (e.g. Steam Friends/Offers)
TOMBSTONE_UNFOCUSED_TTL = 45.0   # Window closed on unfocused desktop -> replacement
TOMBSTONE_SPLASH_TTL = 25.0      # Splash closed on focused desktop (split-second switch)
RECENT_WINDOW_TTL = 15.0         # Startup window still open when main maps
BG_ACTIVATE_GUARD_TTL = 2.5      # Guard against immediate _NET_ACTIVE_WINDOW steal
PROBE_CACHE_TTL = 10.0           # Cache WindowProbe between external_rules & node_add
MAX_TOMBSTONES = 128

MY_UID = os.getuid()
CLK_TCK = os.sysconf(os.sysconf_names["SC_CLK_TCK"])
PR_SET_PDEATHSIG = 1
CRASHPAD_PID_RE = re.compile(rb"--crashpad-handler-pid=(\d+)")


def _set_pdeathsig() -> None:
    try:
        ctypes.CDLL("libc.so.6").prctl(PR_SET_PDEATHSIG, signal.SIGTERM)
    except Exception:
        pass


def _display_key() -> str:
    raw = os.environ.get("DISPLAY", ":0")
    if ":" in raw:
        raw = raw.split(":", 1)[1]
    raw = raw.split(".", 1)[0]
    cleaned = "".join(ch for ch in raw if ch.isalnum() or ch in "_-")
    return cleaned or "0"


def _runtime_dir() -> Path:
    return Path(os.environ.get("XDG_RUNTIME_DIR") or "/tmp")


def socket_path() -> Path:
    return _runtime_dir() / f"bspwm-window-origin-{MY_UID}-{_display_key()}.sock"


def lock_path() -> Path:
    return _runtime_dir() / f"bspwm-window-origin-{MY_UID}-{_display_key()}.lock"


def log_path() -> Path:
    return _runtime_dir() / f"bspwm-window-origin-{MY_UID}.log"


def rofi_pid_path() -> Path:
    return _runtime_dir() / "rofi.pid"


def fmt_hex(val: int) -> str:
    return f"0x{val:08X}"


def parse_id(val: Any) -> int | None:
    if isinstance(val, int):
        return val
    if isinstance(val, str):
        s = val.strip()
        if not s:
            return None
        try:
            return int(s, 0)
        except ValueError:
            return None
    return None


def log(msg: str) -> None:
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] {msg}\n"
    lp = log_path()
    try:
        if lp.exists() and lp.stat().st_size > 250_000:
            tail = lp.read_text(errors="replace").splitlines()[-250:]
            lp.write_text("\n".join(tail) + "\n", encoding="utf-8")
        with open(lp, "a", encoding="utf-8") as fh:
            fh.write(line)
    except OSError:
        pass


def get_boot_time() -> float:
    try:
        with open("/proc/stat", "r", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("btime "):
                    return float(line.split()[1])
    except OSError:
        pass
    return time.time()


BOOT_TIME = get_boot_time()


def read_proc_stat(pid: int) -> tuple[str, int, int, int] | None:
    """Return (comm, ppid, sid, start_ticks) if pid exists and belongs to MY_UID."""
    proc_dir = f"/proc/{pid}"
    try:
        st = os.stat(proc_dir)
        if st.st_uid != MY_UID:
            return None
        with open(f"{proc_dir}/stat", "r", encoding="utf-8", errors="replace") as fh:
            raw = fh.read()
    except OSError:
        return None

    lparen = raw.find("(")
    rparen = raw.rfind(")")
    if lparen == -1 or rparen == -1 or rparen <= lparen:
        return None

    comm = raw[lparen + 1 : rparen]
    rest = raw[rparen + 2 :].split()
    if len(rest) < 20:
        return None
    try:
        ppid = int(rest[1])
        sid = int(rest[3])
        start_ticks = int(rest[19])
    except ValueError:
        return None
    return comm, ppid, sid, start_ticks


def read_launch_env(pid: int) -> tuple[str | None, int | None, float | None, bool]:
    """Read BSPWM_LAUNCH_* variables from /proc/<pid>/environ.

    Returns (token, desktop_id, launch_ts, env_looks_clobbered).
    """
    try:
        with open(f"/proc/{pid}/environ", "rb") as fh:
            raw = fh.read()
    except OSError:
        return None, None, None, False

    token: str | None = None
    desk_id: int | None = None
    ts_val: float | None = None
    valid_kv = 0

    for entry in raw.split(b"\x00"):
        if b"=" in entry:
            valid_kv += 1
        if entry.startswith(b"BSPWM_LAUNCH_TOKEN="):
            token = entry[len(b"BSPWM_LAUNCH_TOKEN=") :].decode("utf-8", "replace").strip() or None
        elif entry.startswith(b"BSPWM_LAUNCH_DESKTOP="):
            desk_str = entry[len(b"BSPWM_LAUNCH_DESKTOP=") :].decode("utf-8", "replace").strip()
            desk_id = parse_id(desk_str)
        elif entry.startswith(b"BSPWM_LAUNCH_TS="):
            ts_str = entry[len(b"BSPWM_LAUNCH_TS=") :].decode("utf-8", "replace").strip()
            try:
                ts_val = float(ts_str)
            except ValueError:
                ts_val = None
        if token is not None and desk_id is not None and ts_val is not None:
            break

    return token, desk_id, ts_val, (valid_kv <= 1)


def _list_direct_children(pid: int) -> list[int]:
    children: list[int] = []
    seen: set[int] = set()
    task_dir = f"/proc/{pid}/task"
    try:
        tids = os.listdir(task_dir)
    except OSError:
        return children
    for tid in tids[:16]:
        try:
            with open(f"{task_dir}/{tid}/children", "r", encoding="utf-8") as fh:
                for tok in fh.read().split():
                    cpid = int(tok)
                    if cpid not in seen:
                        seen.add(cpid)
                        children.append(cpid)
        except (OSError, ValueError):
            continue
    return children


def find_crashpad_launch_env(pid: int) -> tuple[str | None, int | None, float | None]:
    """Recover BSPWM_LAUNCH_* via Chromium/Electron chrome_crashpad_handler.

    Chromium/Electron main processes wipe /proc/<pid>/environ via setproctitle,
    and some AppImages (e.g. Lunar Client) also call setsid(). However, their
    child GPU/renderer processes pass --crashpad-handler-pid=<cpid>, and the
    crashpad handler retains the full un-clobbered launch environment.
    """
    queue: list[tuple[int, int]] = [(pid, 0)]
    visited: set[int] = {pid}
    checked_crashpads: set[int] = set()

    while queue:
        cur, depth = queue.pop(0)
        if depth >= 2:
            continue
        for cpid in _list_direct_children(cur)[:24]:
            if cpid in visited:
                continue
            visited.add(cpid)
            try:
                with open(f"/proc/{cpid}/cmdline", "rb") as fh:
                    cmd = fh.read()
            except OSError:
                continue
            m = CRASHPAD_PID_RE.search(cmd)
            if m:
                hp = int(m.group(1))
                if hp not in checked_crashpads and read_proc_stat(hp) is not None:
                    checked_crashpads.add(hp)
                    tok, desk, ts_val, _ = read_launch_env(hp)
                    if tok and desk is not None:
                        return tok, desk, ts_val
            if depth + 1 < 2:
                queue.append((cpid, depth + 1))

    return None, None, None


def walk_process_lineage(
    pid: int,
) -> tuple[
    list[tuple[int, int]],
    list[int],
    tuple[str | None, int | None, float | None],
    float | None,
]:
    """Walk up from pid to session boundary.

    Returns:
      ancestors: list of (pid, start_ticks) starting with pid itself, excluding session boundaries.
      sids: ordered unique Linux kernel Session IDs encountered along the lineage.
      launch_env: first (token, desktop_id, launch_ts) found walking up (or via crashpad fallback).
      proc_start_epoch: wall-clock start time of pid.
    """
    ancestors: list[tuple[int, int]] = []
    sids: list[int] = []
    seen: set[int] = set()
    seen_sids: set[int] = set()
    launch_env: tuple[str | None, int | None, float | None] = (None, None, None)
    proc_start_epoch: float | None = None
    leaf_env_clobbered = False

    cur = pid
    for depth in range(32):
        if cur <= 1 or cur in seen:
            break
        seen.add(cur)
        info = read_proc_stat(cur)
        if info is None:
            break
        comm, ppid, sid, start_ticks = info
        if depth > 0 and comm in SESSION_BOUNDARY_COMMS:
            break

        if depth == 0:
            proc_start_epoch = BOOT_TIME + (start_ticks / CLK_TCK)

        ancestors.append((cur, start_ticks))
        if sid > 1 and sid not in seen_sids:
            seen_sids.add(sid)
            sids.append(sid)

        if launch_env[0] is None:
            tok, desk, ts_val, clobbered = read_launch_env(cur)
            if depth == 0:
                leaf_env_clobbered = clobbered
            if tok and desk is not None:
                launch_env = (tok, desk, ts_val)

        if comm in SESSION_BOUNDARY_COMMS:
            break
        cur = ppid

    if launch_env[0] is None and leaf_env_clobbered:
        tok, desk, ts_val = find_crashpad_launch_env(pid)
        if tok and desk is not None:
            launch_env = (tok, desk, ts_val)

    return ancestors, sids, launch_env, proc_start_epoch


def find_flatpak_launch_env(flatpak_app_id: str) -> tuple[str | None, int | None, float | None]:
    """Recover BSPWM_LAUNCH_* from host flatpak/bwrap wrapper when _NET_WM_PID is namespaced."""
    best: tuple[str | None, int | None, float | None] = (None, None, None)
    best_ts = -1.0
    target_bytes = flatpak_app_id.encode("utf-8", "ignore")

    try:
        entries = os.listdir("/proc")
    except OSError:
        return best

    for name in entries:
        if not name.isdigit():
            continue
        pid = int(name)
        info = read_proc_stat(pid)
        if info is None:
            continue
        comm, _, _, _ = info
        if comm not in ("flatpak", "bwrap"):
            continue
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as fh:
                cmd = fh.read()
        except OSError:
            continue
        if target_bytes not in cmd:
            continue
        tok, desk, ts_val, _ = read_launch_env(pid)
        if tok and desk is not None:
            cmp_ts = ts_val if ts_val is not None else 0.0
            if cmp_ts > best_ts:
                best = (tok, desk, ts_val)
                best_ts = cmp_ts
    return best


def _extract_quoted_strings(val: str) -> list[str]:
    return [m.group(1) for m in re.finditer(r'"((?:\\.|[^"\\])*)"', val)]


def _parse_xprop_size_pair(text: str, label: str) -> tuple[int, int] | None:
    m = re.search(rf"{re.escape(label)}:\s*(\d+)\s+by\s+(\d+)", text)
    if not m:
        return None
    return int(m.group(1)), int(m.group(2))


@dataclass
class WindowProbe:
    wid: int
    wm_class: str = ""
    wm_instance: str = ""
    wm_name: str = ""
    pid: int | None = None
    ancestors: list[tuple[int, int]] = field(default_factory=list)
    sids: list[int] = field(default_factory=list)
    proc_start_epoch: float | None = None
    window_types: set[str] = field(default_factory=set)
    transient_for: int | None = None
    client_leader: int | None = None
    flatpak_id: str | None = None
    fixed_or_small_hints: bool = False
    is_splash_like: bool = False
    launch_token: str | None = None
    launch_desktop_id: int | None = None
    launch_ts: float | None = None
    probed_at: float = field(default_factory=time.monotonic)


def probe_window(
    wid: int,
    fallback_class: str = "",
    fallback_instance: str = "",
    is_floating: bool = False,
) -> WindowProbe:
    """Inspect a window with a single fast xprop call plus /proc reads."""
    probe = WindowProbe(wid=wid, wm_class=fallback_class, wm_instance=fallback_instance)

    try:
        res = subprocess.run(
            [
                "xprop",
                "-id",
                fmt_hex(wid),
                "_NET_WM_PID",
                "WM_CLASS",
                "_NET_WM_WINDOW_TYPE",
                "WM_TRANSIENT_FOR",
                "WM_CLIENT_LEADER",
                "WM_HINTS",
                "WM_NORMAL_HINTS",
                "_NET_WM_NAME",
                "WM_NAME",
                "_FLATPAK_APP_ID",
            ],
            capture_output=True,
            text=True,
            timeout=0.12,
        )
        out = res.stdout if res.returncode == 0 else ""
    except (subprocess.TimeoutExpired, OSError):
        out = ""

    if out:
        m_pid = re.search(r"^_NET_WM_PID\([^)]+\)\s*=\s*(\d+)", out, re.MULTILINE)
        if m_pid:
            cand_pid = int(m_pid.group(1))
            if read_proc_stat(cand_pid) is not None:
                probe.pid = cand_pid

        m_cls = re.search(r"^WM_CLASS\([^)]+\)\s*=\s*(.+)$", out, re.MULTILINE)
        if m_cls:
            parts = _extract_quoted_strings(m_cls.group(1))
            if len(parts) >= 1 and not probe.wm_instance:
                probe.wm_instance = parts[0]
            if len(parts) >= 2 and not probe.wm_class:
                probe.wm_class = parts[1]

        m_type = re.search(r"^_NET_WM_WINDOW_TYPE\([^)]+\)\s*=\s*(.+)$", out, re.MULTILINE)
        if m_type:
            probe.window_types = {
                tok.strip() for tok in m_type.group(1).split(",") if tok.strip()
            }

        m_trans = re.search(
            r"^WM_TRANSIENT_FOR\([^)]+\):.*window id #\s*(0x[0-9a-fA-F]+|\d+)",
            out,
            re.MULTILINE,
        )
        if m_trans:
            probe.transient_for = parse_id(m_trans.group(1))

        m_leader = re.search(
            r"^WM_CLIENT_LEADER\([^)]+\):.*window id #\s*(0x[0-9a-fA-F]+|\d+)",
            out,
            re.MULTILINE,
        )
        if m_leader:
            probe.client_leader = parse_id(m_leader.group(1))
        else:
            m_group = re.search(
                r"window id # of group leader:\s*(0x[0-9a-fA-F]+|\d+)",
                out,
            )
            if m_group:
                probe.client_leader = parse_id(m_group.group(1))

        for prop_name in ("_NET_WM_NAME", "WM_NAME"):
            m_name = re.search(rf"^{prop_name}\([^)]+\)\s*=\s*(.+)$", out, re.MULTILINE)
            if m_name:
                q = _extract_quoted_strings(m_name.group(1))
                if q and q[0]:
                    probe.wm_name = q[0]
                    break

        m_fp = re.search(r"^_FLATPAK_APP_ID\([^)]+\)\s*=\s*(.+)$", out, re.MULTILINE)
        if m_fp:
            q = _extract_quoted_strings(m_fp.group(1))
            if q and q[0]:
                probe.flatpak_id = q[0]

        min_sz = _parse_xprop_size_pair(out, "program specified minimum size")
        max_sz = _parse_xprop_size_pair(out, "program specified maximum size")
        prog_sz = _parse_xprop_size_pair(out, "program specified size") or _parse_xprop_size_pair(
            out, "user specified size"
        )

        if min_sz and max_sz and min_sz == max_sz and 0 < min_sz[0] <= 900 and 0 < min_sz[1] <= 750:
            probe.fixed_or_small_hints = True
        elif max_sz and 0 < max_sz[0] <= 700 and 0 < max_sz[1] <= 600:
            probe.fixed_or_small_hints = True
        elif prog_sz and 0 < prog_sz[0] <= 650 and 0 < prog_sz[1] <= 550:
            probe.fixed_or_small_hints = True

    if probe.pid is not None:
        ancestors, sids, launch_env, start_epoch = walk_process_lineage(probe.pid)
        probe.ancestors = ancestors
        probe.sids = sids
        probe.launch_token, probe.launch_desktop_id, probe.launch_ts = launch_env
        probe.proc_start_epoch = start_epoch

    if probe.launch_token is None and probe.flatpak_id:
        tok, desk, ts_val = find_flatpak_launch_env(probe.flatpak_id)
        probe.launch_token, probe.launch_desktop_id, probe.launch_ts = tok, desk, ts_val

    probe.is_splash_like = classify_splash_like(
        window_types=probe.window_types,
        fixed_or_small_hints=probe.fixed_or_small_hints,
        wm_name=probe.wm_name,
        is_floating=is_floating,
    )
    return probe


def classify_splash_like(
    window_types: set[str],
    fixed_or_small_hints: bool,
    wm_name: str,
    is_floating: bool,
) -> bool:
    if "_NET_WM_WINDOW_TYPE_SPLASH" in window_types:
        return True
    if "_NET_WM_WINDOW_TYPE_UTILITY" in window_types:
        return True
    if is_floating:
        return True
    if fixed_or_small_hints:
        return True
    if wm_name and EXPLICIT_SPLASH_TITLE_RE.search(wm_name):
        return True
    return False


@dataclass
class WindowRecord:
    wid: int
    monitor_id: int
    desktop_id: int
    wm_class: str = ""
    wm_instance: str = ""
    wm_name: str = ""
    pid: int | None = None
    ancestors: list[tuple[int, int]] = field(default_factory=list)
    window_types: set[str] = field(default_factory=set)
    transient_for: int | None = None
    client_leader: int | None = None
    flatpak_id: str | None = None
    fixed_or_small_hints: bool = False
    state: str = "tiled"
    is_splash_like: bool = False
    launch_token: str | None = None
    created_at: float = field(default_factory=time.monotonic)


@dataclass
class TokenState:
    token: str
    desktop_id: int
    launch_wall_ts: float
    created_mono: float = field(default_factory=time.monotonic)
    state: str = "PENDING"  # PENDING | SPLASH_ACTIVE | TRANSITIONING | STARTUP_SETTLING | DONE
    open_wids: set[int] = field(default_factory=set)
    splash_wids: set[int] = field(default_factory=set)
    last_splash_closed_at: float | None = None
    last_closed_at: float | None = None
    first_main_mapped_at: float | None = None


@dataclass
class Tombstone:
    desktop_id: int
    closed_at: float
    expires_at: float
    was_splash_like: bool
    closed_while_unfocused: bool
    ancestors: set[tuple[int, int]] = field(default_factory=set)
    client_leader: int | None = None
    wm_class_lower: str = ""
    flatpak_id: str | None = None
    launch_token: str | None = None


@dataclass
class BgPlacement:
    target_desktop_id: int
    return_desktop_id: int
    expires_at: float
    target_focused_at: float | None = None


def parse_consequences(consequences: str) -> dict[str, str]:
    parsed: dict[str, str] = {}
    for part in consequences.split():
        if "=" in part:
            k, v = part.split("=", 1)
            parsed[k.strip()] = v.strip()
    return parsed


class WindowOriginDaemon:
    def __init__(self, debug: bool = False) -> None:
        self.debug = debug
        self.monitors: dict[int, dict[str, Any]] = {}
        self.desktops: dict[int, dict[str, Any]] = {}
        self.focused_monitor_id: int | None = None
        self.focused_desktop_id: int | None = None
        self.prev_focused_desktop_id: int | None = None

        self.windows: dict[int, WindowRecord] = {}
        self.tokens: dict[str, TokenState] = {}
        self.sid_to_token: dict[int, str] = {}
        self.tombstones: list[Tombstone] = []
        self.pending_probes: dict[int, WindowProbe] = {}
        self.bg_placed: dict[int, BgPlacement] = {}

        self._sub_proc: subprocess.Popen[bytes] | None = None
        self._sub_buf: bytes = b""
        self._running = True

    def _dlog(self, msg: str) -> None:
        if self.debug:
            log(msg)

    # ------------------------------------------------------------------
    # Initial state hydration from `bspc wm -d` (ONLY outside rule handler)
    # ------------------------------------------------------------------
    def _collect_nodes(self, node: dict[str, Any] | None, mon_id: int, desk_id: int) -> None:
        if not isinstance(node, dict):
            return
        client = node.get("client")
        wid = parse_id(node.get("id"))
        if client and wid is not None:
            cls = str(client.get("className") or "")
            inst = str(client.get("instanceName") or "")
            state = str(client.get("state") or "tiled")
            probe = probe_window(wid, fallback_class=cls, fallback_instance=inst)
            is_splash = classify_splash_like(
                probe.window_types,
                probe.fixed_or_small_hints,
                probe.wm_name,
                is_floating=(state == "floating"),
            )
            rec = WindowRecord(
                wid=wid,
                monitor_id=mon_id,
                desktop_id=desk_id,
                wm_class=probe.wm_class or cls,
                wm_instance=probe.wm_instance or inst,
                wm_name=probe.wm_name,
                pid=probe.pid,
                ancestors=probe.ancestors,
                window_types=probe.window_types,
                transient_for=probe.transient_for,
                client_leader=probe.client_leader,
                flatpak_id=probe.flatpak_id,
                fixed_or_small_hints=probe.fixed_or_small_hints,
                state=state,
                is_splash_like=is_splash,
                launch_token=probe.launch_token,
                # Mark pre-existing windows as old so they don't look like startup windows
                created_at=time.monotonic() - 3600.0,
            )
            self.windows[wid] = rec
            # Mark any token found on an already-open normal window as DONE so
            # reloading bspwm never resurrects stale tokens (e.g. from kitty).
            if probe.launch_token and not is_splash:
                tok = self.tokens.get(probe.launch_token)
                if tok is None:
                    self.tokens[probe.launch_token] = TokenState(
                        token=probe.launch_token,
                        desktop_id=desk_id,
                        launch_wall_ts=probe.launch_ts or (time.time() - 3600.0),
                        state="DONE",
                        open_wids={wid},
                        first_main_mapped_at=time.monotonic() - 3600.0,
                    )
                else:
                    tok.state = "DONE"
                    tok.open_wids.add(wid)

        self._collect_nodes(node.get("firstChild"), mon_id, desk_id)
        self._collect_nodes(node.get("secondChild"), mon_id, desk_id)

    def hydrate_from_bspwm(self) -> bool:
        try:
            res = subprocess.run(
                ["bspc", "wm", "-d"],
                capture_output=True,
                text=True,
                timeout=3.0,
            )
            if res.returncode != 0 or not res.stdout.strip():
                return False
            dump = json.loads(res.stdout)
        except Exception as exc:
            log(f"hydrate_from_bspwm failed: {exc}")
            return False

        self.monitors.clear()
        self.desktops.clear()
        self.windows.clear()

        self.focused_monitor_id = parse_id(dump.get("focusedMonitorId"))
        for mon in dump.get("monitors", []):
            mon_id = parse_id(mon.get("id"))
            if mon_id is None:
                continue
            mon_focused_desk = parse_id(mon.get("focusedDesktopId"))
            self.monitors[mon_id] = {
                "name": str(mon.get("name") or ""),
                "focused_desktop_id": mon_focused_desk,
            }
            for desk in mon.get("desktops", []):
                desk_id = parse_id(desk.get("id"))
                if desk_id is None:
                    continue
                self.desktops[desk_id] = {
                    "name": str(desk.get("name") or ""),
                    "monitor_id": mon_id,
                }
                self._collect_nodes(desk.get("root"), mon_id, desk_id)

        if self.focused_monitor_id in self.monitors:
            self.focused_desktop_id = self.monitors[self.focused_monitor_id]["focused_desktop_id"]
        elif self.desktops:
            self.focused_desktop_id = next(iter(self.desktops))

        log(
            f"Hydrated state: monitors={len(self.monitors)} desktops={len(self.desktops)} "
            f"windows={len(self.windows)} focused={fmt_hex(self.focused_desktop_id) if self.focused_desktop_id else 'none'}"
        )
        return True

    # ------------------------------------------------------------------
    # bspc subscribe event ingestion
    # ------------------------------------------------------------------
    def start_subscribe(self) -> subprocess.Popen[bytes]:
        proc = subprocess.Popen(
            [
                "bspc",
                "subscribe",
                "monitor_add",
                "monitor_remove",
                "monitor_focus",
                "desktop_add",
                "desktop_remove",
                "desktop_rename",
                "desktop_transfer",
                "desktop_focus",
                "node_add",
                "node_remove",
                "node_transfer",
                "node_state",
                "node_activate",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            preexec_fn=_set_pdeathsig,
        )
        assert proc.stdout is not None
        os.set_blocking(proc.stdout.fileno(), False)
        self._sub_proc = proc
        self._sub_buf = b""
        return proc

    def drain_subscribe(self) -> bool:
        """Read all immediately available bytes from bspc subscribe without blocking.

        Returns False on EOF (bspc subscribe exited), True otherwise.
        """
        if self._sub_proc is None or self._sub_proc.stdout is None:
            return False
        fd = self._sub_proc.stdout.fileno()
        eof = False
        while True:
            try:
                chunk = os.read(fd, 65536)
                if not chunk:
                    eof = True
                    break
                self._sub_buf += chunk
            except BlockingIOError:
                break
            except OSError:
                eof = True
                break

        lines: list[str] = []
        while b"\n" in self._sub_buf:
            raw_line, self._sub_buf = self._sub_buf.split(b"\n", 1)
            text = raw_line.decode("utf-8", "replace").strip()
            if text:
                lines.append(text)

        if lines:
            self._process_event_batch(lines)

        return not eof

    def _rofi_recently_active(self) -> bool:
        rp = rofi_pid_path()
        try:
            st = rp.stat()
            if time.time() - st.st_mtime < 1.5:
                return True
        except OSError:
            pass
        return False

    def _process_event_batch(self, lines: list[str]) -> None:
        for line in lines:
            self._handle_bspc_event(line)

    def _handle_bspc_event(self, line: str) -> None:
        parts = line.split()
        if not parts:
            return
        ev = parts[0]
        now = time.monotonic()

        if ev == "monitor_add" and len(parts) >= 3:
            mon_id = parse_id(parts[1])
            if mon_id is not None:
                self.monitors.setdefault(mon_id, {"name": parts[2], "focused_desktop_id": None})
                self.monitors[mon_id]["name"] = parts[2]

        elif ev == "monitor_remove" and len(parts) >= 2:
            mon_id = parse_id(parts[1])
            if mon_id is not None:
                self.monitors.pop(mon_id, None)
                stale_desks = [d for d, info in self.desktops.items() if info["monitor_id"] == mon_id]
                for d in stale_desks:
                    self.desktops.pop(d, None)

        elif ev == "monitor_focus" and len(parts) >= 2:
            mon_id = parse_id(parts[1])
            if mon_id is not None:
                self.focused_monitor_id = mon_id
                mon_info = self.monitors.get(mon_id)
                if mon_info and mon_info.get("focused_desktop_id") is not None:
                    new_desk = mon_info["focused_desktop_id"]
                    if new_desk != self.focused_desktop_id:
                        self.prev_focused_desktop_id = self.focused_desktop_id
                        self.focused_desktop_id = new_desk

        elif ev == "desktop_add" and len(parts) >= 4:
            mon_id = parse_id(parts[1])
            desk_id = parse_id(parts[2])
            if mon_id is not None and desk_id is not None:
                self.desktops[desk_id] = {"name": parts[3], "monitor_id": mon_id}
                self.monitors.setdefault(mon_id, {"name": "", "focused_desktop_id": desk_id})
                if self.monitors[mon_id]["focused_desktop_id"] is None:
                    self.monitors[mon_id]["focused_desktop_id"] = desk_id

        elif ev == "desktop_remove" and len(parts) >= 3:
            desk_id = parse_id(parts[2])
            if desk_id is not None:
                self.desktops.pop(desk_id, None)

        elif ev == "desktop_rename" and len(parts) >= 5:
            desk_id = parse_id(parts[2])
            if desk_id is not None and desk_id in self.desktops:
                self.desktops[desk_id]["name"] = parts[4]

        elif ev == "desktop_transfer" and len(parts) >= 4:
            desk_id = parse_id(parts[2])
            dst_mon = parse_id(parts[3])
            if desk_id is not None and dst_mon is not None and desk_id in self.desktops:
                self.desktops[desk_id]["monitor_id"] = dst_mon

        elif ev == "desktop_focus" and len(parts) >= 3:
            mon_id = parse_id(parts[1])
            desk_id = parse_id(parts[2])
            if mon_id is not None and desk_id is not None:
                self.monitors.setdefault(mon_id, {"name": "", "focused_desktop_id": desk_id})
                self.monitors[mon_id]["focused_desktop_id"] = desk_id
                self.focused_monitor_id = mon_id
                if desk_id != self.focused_desktop_id:
                    self.prev_focused_desktop_id = self.focused_desktop_id
                    self.focused_desktop_id = desk_id
                # Stamp when the target desktop became focused so _on_node_activate
                # can distinguish a paired _NET_ACTIVE_WINDOW jump (<150ms) from a
                # deliberate earlier user desktop switch.
                for bg in self.bg_placed.values():
                    if bg.target_desktop_id == desk_id and bg.target_focused_at is None:
                        bg.target_focused_at = now

        elif ev == "node_add" and len(parts) >= 5:
            mon_id = parse_id(parts[1])
            desk_id = parse_id(parts[2])
            wid = parse_id(parts[4])
            if mon_id is not None and desk_id is not None and wid is not None:
                self._on_node_add(mon_id, desk_id, wid, now)

        elif ev == "node_remove" and len(parts) >= 4:
            desk_id = parse_id(parts[2])
            wid = parse_id(parts[3])
            if wid is not None:
                self._on_node_remove(desk_id, wid, now)

        elif ev == "node_transfer" and len(parts) >= 7:
            dst_mon = parse_id(parts[4])
            dst_desk = parse_id(parts[5])
            wid = parse_id(parts[3])
            if dst_mon is not None and dst_desk is not None and wid is not None:
                self._on_node_transfer(dst_mon, dst_desk, wid)

        elif ev == "node_state" and len(parts) >= 6:
            wid = parse_id(parts[3])
            state_name = parts[4]
            state_val = parts[5]
            if wid is not None and wid in self.windows and state_val == "on":
                self._on_node_state(wid, state_name, now)

        elif ev == "node_activate" and len(parts) >= 4:
            desk_id = parse_id(parts[2])
            wid = parse_id(parts[3])
            if desk_id is not None and wid is not None:
                self._on_node_activate(desk_id, wid, now)

    def _lookup_launch_token_for_probe(self, probe: WindowProbe) -> tuple[str | None, int | None, float | None]:
        """Resolve launch token from direct env/crashpad first, falling back to registered kernel SID."""
        if probe.launch_token and probe.launch_desktop_id is not None:
            return probe.launch_token, probe.launch_desktop_id, probe.launch_ts
        for sid in probe.sids:
            tok_key = self.sid_to_token.get(sid)
            if tok_key:
                tok = self.tokens.get(tok_key)
                if tok is not None:
                    return tok.token, tok.desktop_id, tok.launch_wall_ts
        return None, None, None

    def _on_node_add(self, mon_id: int, desk_id: int, wid: int, now: float) -> None:
        probe = self.pending_probes.pop(wid, None)
        if probe is None:
            probe = probe_window(wid)

        resolved_tok, _, _ = self._lookup_launch_token_for_probe(probe)
        if resolved_tok and not probe.launch_token:
            probe.launch_token = resolved_tok

        rec = WindowRecord(
            wid=wid,
            monitor_id=mon_id,
            desktop_id=desk_id,
            wm_class=probe.wm_class,
            wm_instance=probe.wm_instance,
            wm_name=probe.wm_name,
            pid=probe.pid,
            ancestors=probe.ancestors,
            window_types=probe.window_types,
            transient_for=probe.transient_for,
            client_leader=probe.client_leader,
            flatpak_id=probe.flatpak_id,
            fixed_or_small_hints=probe.fixed_or_small_hints,
            state="tiled",
            is_splash_like=probe.is_splash_like,
            launch_token=probe.launch_token,
            created_at=now,
        )
        self.windows[wid] = rec

        if rec.launch_token:
            tok = self.tokens.get(rec.launch_token)
            if tok is not None and tok.state != "DONE":
                tok.open_wids.add(wid)
                tok.desktop_id = desk_id
                if rec.is_splash_like:
                    tok.splash_wids.add(wid)
                    if tok.state in ("PENDING", "TRANSITIONING"):
                        tok.state = "SPLASH_ACTIVE"
                else:
                    if tok.first_main_mapped_at is None:
                        tok.first_main_mapped_at = now
                    tok.state = "STARTUP_SETTLING"

        self._dlog(
            f"node_add wid={fmt_hex(wid)} desk={fmt_hex(desk_id)} class={rec.wm_class!r} "
            f"inst={rec.wm_instance!r} name={rec.wm_name!r} pid={rec.pid} splash={rec.is_splash_like} "
            f"tok={rec.launch_token}"
        )

    def _on_node_state(self, wid: int, state_name: str, now: float) -> None:
        rec = self.windows.get(wid)
        if rec is None:
            return
        rec.state = state_name
        if state_name == "floating" and (now - rec.created_at) <= 2.0:
            # bspwm auto-floats fixed-size / dialog / splash windows right on add
            newly_splash = classify_splash_like(
                rec.window_types,
                rec.fixed_or_small_hints,
                rec.wm_name,
                is_floating=True,
            )
            if newly_splash and not rec.is_splash_like:
                rec.is_splash_like = True
                if rec.launch_token:
                    tok = self.tokens.get(rec.launch_token)
                    if tok and tok.state != "DONE":
                        tok.splash_wids.add(wid)
                        if len(tok.open_wids - tok.splash_wids) == 0:
                            tok.state = "SPLASH_ACTIVE"
                            tok.first_main_mapped_at = None

    def _on_node_transfer(self, dst_mon: int, dst_desk: int, wid: int) -> None:
        rec = self.windows.get(wid)
        if rec is None:
            return
        old_desk = rec.desktop_id
        rec.monitor_id = dst_mon
        rec.desktop_id = dst_desk
        if rec.launch_token:
            tok = self.tokens.get(rec.launch_token)
            if tok and tok.state != "DONE":
                tok.desktop_id = dst_desk
        self._dlog(
            f"node_transfer wid={fmt_hex(wid)} {fmt_hex(old_desk)} -> {fmt_hex(dst_desk)}"
        )

    def _on_node_remove(self, desk_id: int | None, wid: int, now: float) -> None:
        self.pending_probes.pop(wid, None)
        self.bg_placed.pop(wid, None)
        rec = self.windows.pop(wid, None)
        if rec is None:
            return

        win_desk = desk_id if desk_id is not None else rec.desktop_id
        closed_while_unfocused = (
            self.focused_desktop_id is not None and win_desk != self.focused_desktop_id
        )

        # Check whether this process tree or token has any other open windows left
        anc_set = set(rec.ancestors)
        remaining_same_tree = False
        if anc_set:
            for other in self.windows.values():
                if other.ancestors and (anc_set & set(other.ancestors)):
                    remaining_same_tree = True
                    break

        win_age = now - rec.created_at
        if rec.launch_token:
            tok = self.tokens.get(rec.launch_token)
            if tok is not None:
                tok.open_wids.discard(wid)
                was_splash = wid in tok.splash_wids or rec.is_splash_like
                tok.splash_wids.discard(wid)
                if was_splash:
                    tok.last_splash_closed_at = now
                    if not tok.open_wids:
                        tok.state = "SPLASH_ACTIVE"
                if (
                    not tok.open_wids
                    and closed_while_unfocused
                    and (tok.state != "DONE" or win_age <= 600.0)
                ):
                    # Last window of this app closed on an unfocused desktop (e.g. updater
                    # finishing after a few minutes): re-arm token for transition!
                    tok.last_closed_at = now
                    tok.desktop_id = win_desk
                    tok.state = "TRANSITIONING"

        # Record a Tombstone whenever:
        # 1) A splash-like window closes (even if user was on the desktop right as they switched), OR
        # 2) The last window of a relatively young process tree (<=10m) closes on an UNFOCUSED
        #    desktop (the user wasn't even on that desktop -> classic updater/launcher replacement!).
        ephemeral_popup = bool(
            rec.window_types
            & {
                "_NET_WM_WINDOW_TYPE_POPUP_MENU",
                "_NET_WM_WINDOW_TYPE_DROPDOWN_MENU",
                "_NET_WM_WINDOW_TYPE_MENU",
                "_NET_WM_WINDOW_TYPE_TOOLTIP",
                "_NET_WM_WINDOW_TYPE_NOTIFICATION",
            }
        )
        should_tombstone = (not ephemeral_popup) and (
            rec.is_splash_like
            or (closed_while_unfocused and not remaining_same_tree and win_age <= 600.0)
        )
        if should_tombstone and win_desk in self.desktops:
            ttl = TOMBSTONE_UNFOCUSED_TTL if (closed_while_unfocused or rec.is_splash_like) else TOMBSTONE_SPLASH_TTL
            if not closed_while_unfocused and rec.is_splash_like:
                ttl = TOMBSTONE_SPLASH_TTL
            cls_lower = rec.wm_class.lower().strip()
            if cls_lower in GENERIC_WM_CLASSES:
                cls_lower = ""
            self.tombstones.append(
                Tombstone(
                    desktop_id=win_desk,
                    closed_at=now,
                    expires_at=now + ttl,
                    was_splash_like=rec.is_splash_like,
                    closed_while_unfocused=closed_while_unfocused,
                    ancestors=anc_set,
                    client_leader=rec.client_leader,
                    wm_class_lower=cls_lower,
                    flatpak_id=rec.flatpak_id,
                    launch_token=rec.launch_token,
                )
            )
            if len(self.tombstones) > MAX_TOMBSTONES:
                self.tombstones = self.tombstones[-MAX_TOMBSTONES:]
            self._dlog(
                f"tombstone created desk={fmt_hex(win_desk)} class={cls_lower!r} "
                f"splash={rec.is_splash_like} unfocused={closed_while_unfocused} ttl={ttl}s"
            )

    def _on_node_activate(self, desk_id: int, wid: int, now: float) -> None:
        bg = self.bg_placed.pop(wid, None)
        if bg is None or now > bg.expires_at:
            return
        if desk_id != bg.target_desktop_id:
            return
        # If the user had already switched to target_desktop >150ms ago, don't fight them.
        if bg.target_focused_at is not None and (now - bg.target_focused_at) > 0.15:
            return
        if self._rofi_recently_active():
            return
        restore_desk = bg.return_desktop_id
        if restore_desk not in self.desktops or restore_desk == desk_id:
            return
        self._dlog(
            f"blocking post-map _NET_ACTIVE_WINDOW focus steal by wid={fmt_hex(wid)} "
            f"on {fmt_hex(desk_id)}, restoring {fmt_hex(restore_desk)}"
        )
        try:
            subprocess.Popen(
                ["bspc", "desktop", "-f", fmt_hex(restore_desk)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError:
            pass

    # ------------------------------------------------------------------
    # Token lifecycle evaluation
    # ------------------------------------------------------------------
    def _is_token_active(self, tok: TokenState, now_mono: float, now_wall: float) -> bool:
        if tok.state == "DONE":
            return False
        if tok.desktop_id not in self.desktops:
            tok.state = "DONE"
            return False

        if tok.state == "PENDING":
            if (now_wall - tok.launch_wall_ts) <= TOKEN_PENDING_TTL:
                return True
            tok.state = "DONE"
            return False

        if tok.state == "SPLASH_ACTIVE":
            # Active indefinitely while any splash window is alive on screen!
            alive_splashes = [w for w in tok.splash_wids if w in self.windows]
            if alive_splashes:
                return True
            if tok.last_splash_closed_at is not None and (now_mono - tok.last_splash_closed_at) <= TOKEN_SPLASH_GRACE_TTL:
                return True
            if tok.open_wids:
                # Splash transitioned into remaining open window(s)
                if tok.first_main_mapped_at is not None and (now_mono - tok.first_main_mapped_at) <= TOKEN_SETTLE_TTL:
                    return True
            tok.state = "DONE"
            return False

        if tok.state == "TRANSITIONING":
            if tok.last_closed_at is not None and (now_mono - tok.last_closed_at) <= TOMBSTONE_UNFOCUSED_TTL:
                return True
            tok.state = "DONE"
            return False

        if tok.state == "STARTUP_SETTLING":
            if tok.first_main_mapped_at is not None and (now_mono - tok.first_main_mapped_at) <= TOKEN_SETTLE_TTL:
                return True
            # Still active if a splash window is open
            if any(w in self.windows for w in tok.splash_wids):
                return True
            tok.state = "DONE"
            return False

        return False

    # ------------------------------------------------------------------
    # Rule resolution (STRICTLY NO `bspc` CALLS!)
    # ------------------------------------------------------------------
    def _resolve_target_desktop(
        self, probe: WindowProbe, now_mono: float, now_wall: float
    ) -> tuple[int | None, str]:
        anc_set = set(probe.ancestors)

        # Priority 1: Explicit WM_TRANSIENT_FOR parent window
        if probe.transient_for is not None:
            parent = self.windows.get(probe.transient_for)
            if parent is not None and parent.desktop_id in self.desktops:
                return parent.desktop_id, "transient_for"

        # Priority 2: Active launch token (via env, crashpad fallback, or kernel SID)
        eff_token, eff_desk, eff_ts = self._lookup_launch_token_for_probe(probe)
        if eff_token and eff_desk is not None:
            if not probe.launch_token:
                probe.launch_token = eff_token
                probe.launch_desktop_id = eff_desk
                probe.launch_ts = eff_ts
            tok = self.tokens.get(eff_token)
            if tok is None:
                launch_wall = eff_ts if eff_ts is not None else now_wall
                if (
                    eff_desk in self.desktops
                    and (now_wall - launch_wall) <= TOKEN_PENDING_TTL
                ):
                    tok = TokenState(
                        token=eff_token,
                        desktop_id=eff_desk,
                        launch_wall_ts=launch_wall,
                        created_mono=now_mono,
                        state="PENDING",
                    )
                    self.tokens[eff_token] = tok

            if tok is not None and self._is_token_active(tok, now_mono, now_wall):
                # Important: STOP searching even if tok.desktop_id == focused_desktop_id,
                # so a stale lower-priority tombstone never overrides a fresh launch!
                return tok.desktop_id, f"launch_token({tok.state})"

        # Priority 3: Live splash/startup window in the same process tree or client_leader
        # (Order B: main window maps while splash window is still open!)
        best_live: tuple[int, float, int] | None = None  # (score, created_at, desktop_id)
        for other in self.windows.values():
            if other.desktop_id not in self.desktops:
                continue
            in_startup = other.is_splash_like or (now_mono - other.created_at) <= RECENT_WINDOW_TTL
            if not in_startup:
                continue

            score = 0
            if probe.client_leader is not None and (
                other.wid == probe.client_leader or other.client_leader == probe.client_leader
            ):
                score = 3
            elif anc_set and other.ancestors and (anc_set & set(other.ancestors)):
                score = 2 if other.is_splash_like else 1

            if score > 0:
                cand = (score, other.created_at, other.desktop_id)
                if best_live is None or cand[:2] > best_live[:2]:
                    best_live = cand

        if best_live is not None:
            return best_live[2], "live_splash_or_startup_tree"

        # Priority 4: Recent Transition Tombstone matching process tree or client_leader
        # (Order A: splash/updater closed -> main window opens, e.g. Steam / Discord)
        best_tomb: Tombstone | None = None
        for tb in self.tombstones:
            if now_mono > tb.expires_at or tb.desktop_id not in self.desktops:
                continue
            matched = False
            if anc_set and tb.ancestors and (anc_set & tb.ancestors):
                matched = True
            elif probe.client_leader is not None and tb.client_leader == probe.client_leader:
                matched = True
            if matched:
                if best_tomb is None or tb.closed_at > best_tomb.closed_at:
                    best_tomb = tb

        if best_tomb is not None:
            return best_tomb.desktop_id, "tombstone_process_tree"

        # Priority 5: Live strict ancestor window (e.g. launched from kitty on desktop II,
        # or game launched from Steam / Minecraft launched from Lunar Client on desktop II)
        if len(probe.ancestors) > 1:
            strict_ancestors = probe.ancestors[1:]  # ordered closest parent -> furthest
            pid_to_wins: dict[tuple[int, int], list[WindowRecord]] = {}
            for w in self.windows.values():
                if w.ancestors and w.desktop_id in self.desktops:
                    pid_to_wins.setdefault(w.ancestors[0], []).append(w)

            for anc_key in strict_ancestors:
                wins = pid_to_wins.get(anc_key)
                if wins:
                    # Prefer most recently created window of that ancestor
                    wins.sort(key=lambda r: r.created_at, reverse=True)
                    return wins[0].desktop_id, f"ancestor_window(pid={anc_key[0]})"

        # Priority 6: Fallback by _FLATPAK_APP_ID or WM_CLASS for PID-namespaced sandboxes
        # or detached auto-updaters whose splash was on an unfocused desktop.
        cls_lower = probe.wm_class.lower().strip()
        if cls_lower in GENERIC_WM_CLASSES:
            cls_lower = ""

        if probe.flatpak_id or cls_lower:
            # 6a. Live splash window of same Flatpak/class on an unfocused desktop
            for other in sorted(self.windows.values(), key=lambda r: r.created_at, reverse=True):
                if other.desktop_id not in self.desktops or not other.is_splash_like:
                    continue
                if other.desktop_id == self.focused_desktop_id:
                    continue
                if probe.flatpak_id and other.flatpak_id == probe.flatpak_id:
                    return other.desktop_id, "live_splash_flatpak"
                if cls_lower and other.wm_class.lower().strip() == cls_lower:
                    return other.desktop_id, "live_splash_class"

            # 6b. Recent splash / unfocused-close tombstone of same Flatpak/class
            best_cls_tb: Tombstone | None = None
            for tb in self.tombstones:
                if now_mono > tb.expires_at or tb.desktop_id not in self.desktops:
                    continue
                if tb.desktop_id == self.focused_desktop_id:
                    continue
                same_app = False
                if probe.flatpak_id and tb.flatpak_id == probe.flatpak_id:
                    same_app = True
                elif cls_lower and tb.wm_class_lower == cls_lower:
                    same_app = True
                if not same_app:
                    continue
                # Safety: if the old window was closed while the user was ON that desktop
                # (possible manual close), only trust it if it was explicitly splash_like
                # and the new process didn't start much later.
                if not tb.closed_while_unfocused and not tb.was_splash_like:
                    continue
                if (
                    not tb.closed_while_unfocused
                    and probe.proc_start_epoch is not None
                    and (probe.proc_start_epoch - (now_wall - (now_mono - tb.closed_at))) > 2.0
                ):
                    continue
                if best_cls_tb is None or tb.closed_at > best_cls_tb.closed_at:
                    best_cls_tb = tb

            if best_cls_tb is not None:
                return best_cls_tb.desktop_id, "tombstone_class"

        return None, "none"

    def handle_rule_request(self, req: dict[str, Any]) -> str:
        # 1. Drain any pending bspc subscribe events FIRST so our desktop/window/tombstone
        #    state is 100% causally up to date up to the instant before MapRequest.
        self.drain_subscribe()

        wid = parse_id(req.get("wid"))
        if wid is None:
            return ""

        cls = str(req.get("class") or "")
        inst = str(req.get("instance") or "")
        consequences = str(req.get("consequences") or "")

        csq = parse_consequences(consequences)
        # Respect explicit static rules (non-empty desktop=, monitor=, node=, or manage=off).
        # Note: bspwm always passes empty placeholders like "monitor= desktop= node=".
        if csq.get("manage") == "off":
            return ""
        if any(csq.get(k) for k in ("desktop", "monitor", "node")):
            return ""

        now_mono = time.monotonic()
        now_wall = time.time()
        probe = probe_window(
            wid,
            fallback_class=cls,
            fallback_instance=inst,
            is_floating=(csq.get("state") == "floating"),
        )
        self.pending_probes[wid] = probe

        target_desk, reason = self._resolve_target_desktop(probe, now_mono, now_wall)
        if target_desk is None or target_desk not in self.desktops:
            self._dlog(
                f"rule wid={fmt_hex(wid)} class={probe.wm_class!r} name={probe.wm_name!r} -> default (no match)"
            )
            return ""

        if target_desk == self.focused_desktop_id:
            self._dlog(
                f"rule wid={fmt_hex(wid)} class={probe.wm_class!r} name={probe.wm_name!r} "
                f"-> stay on focused {fmt_hex(target_desk)} via {reason}"
            )
            return ""

        # Target desktop differs from currently focused desktop -> place silently there!
        if self.focused_desktop_id is not None:
            self.bg_placed[wid] = BgPlacement(
                target_desktop_id=target_desk,
                return_desktop_id=self.focused_desktop_id,
                expires_at=now_mono + BG_ACTIVATE_GUARD_TTL,
            )

        desk_name = self.desktops[target_desk].get("name", "?")
        cur_name = (
            self.desktops[self.focused_desktop_id].get("name", "?")
            if self.focused_desktop_id in self.desktops
            else "?"
        )
        log(
            f"redirect wid={fmt_hex(wid)} class={probe.wm_class!r} name={probe.wm_name!r} "
            f"from={cur_name} to={desk_name}({fmt_hex(target_desk)}) reason={reason}"
        )
        return f"desktop={fmt_hex(target_desk)} follow=off focus=off"

    def handle_register_launch(self, req: dict[str, Any]) -> str:
        self.drain_subscribe()
        tok_key = str(req.get("token") or "").strip()
        desk_id = parse_id(req.get("desktop"))
        sid = parse_id(req.get("sid"))
        try:
            ts_val = float(req.get("ts")) if req.get("ts") is not None else time.time()
        except (TypeError, ValueError):
            ts_val = time.time()

        if not tok_key or desk_id is None or desk_id not in self.desktops:
            return ""

        if tok_key not in self.tokens:
            self.tokens[tok_key] = TokenState(
                token=tok_key,
                desktop_id=desk_id,
                launch_wall_ts=ts_val,
                created_mono=time.monotonic(),
                state="PENDING",
            )
        if sid is not None and sid > 1:
            self.sid_to_token[sid] = tok_key
        self._dlog(
            f"register_launch tok={tok_key} sid={sid} desk={self.desktops[desk_id]['name']}({fmt_hex(desk_id)})"
        )
        return ""

    def handle_status_request(self) -> str:
        self.drain_subscribe()
        now_mono = time.monotonic()
        return json.dumps(
            {
                "focused_monitor": fmt_hex(self.focused_monitor_id) if self.focused_monitor_id else None,
                "focused_desktop": fmt_hex(self.focused_desktop_id) if self.focused_desktop_id else None,
                "focused_desktop_name": (
                    self.desktops[self.focused_desktop_id]["name"]
                    if self.focused_desktop_id in self.desktops
                    else None
                ),
                "desktop_count": len(self.desktops),
                "window_count": len(self.windows),
                "active_tokens": {
                    k: {
                        "desktop": self.desktops.get(t.desktop_id, {}).get("name", fmt_hex(t.desktop_id)),
                        "state": t.state,
                        "open_wids": [fmt_hex(w) for w in t.open_wids],
                        "splash_wids": [fmt_hex(w) for w in t.splash_wids],
                    }
                    for k, t in self.tokens.items()
                    if t.state != "DONE"
                },
                "tombstones": [
                    {
                        "desktop": self.desktops.get(tb.desktop_id, {}).get("name", fmt_hex(tb.desktop_id)),
                        "class": tb.wm_class_lower,
                        "splash": tb.was_splash_like,
                        "unfocused": tb.closed_while_unfocused,
                        "remaining_s": round(max(0.0, tb.expires_at - now_mono), 1),
                    }
                    for tb in self.tombstones
                    if tb.expires_at > now_mono
                ],
            },
            indent=2,
        )

    def prune(self) -> None:
        now_mono = time.monotonic()
        now_wall = time.time()

        self.tombstones = [tb for tb in self.tombstones if tb.expires_at > now_mono]
        for wid in [w for w, p in self.pending_probes.items() if now_mono - p.probed_at > PROBE_CACHE_TTL]:
            self.pending_probes.pop(wid, None)
        for wid in [w for w, bg in self.bg_placed.items() if now_mono > bg.expires_at]:
            self.bg_placed.pop(wid, None)

        # Clean up very old DONE tokens (keep DONE tokens for 2h if any window still exists,
        # otherwise remove after 5 minutes to bound memory).
        stale_tokens: list[str] = []
        for k, tok in self.tokens.items():
            self._is_token_active(tok, now_mono, now_wall)
            if tok.state == "DONE" and not tok.open_wids and (now_wall - tok.launch_wall_ts) > 300.0:
                stale_tokens.append(k)
        for k in stale_tokens:
            self.tokens.pop(k, None)

        stale_sids = [sid for sid, tk in self.sid_to_token.items() if tk not in self.tokens]
        for sid in stale_sids:
            self.sid_to_token.pop(sid, None)

    def _serve_client(self, conn: socket.socket) -> None:
        try:
            conn.settimeout(0.25)
            chunks: list[bytes] = []
            while True:
                data = conn.recv(4096)
                if not data:
                    break
                chunks.append(data)
                if b"\n" in data:
                    break
            raw = b"".join(chunks).decode("utf-8", "replace").strip()
            if not raw:
                return
            req = json.loads(raw)
            cmd = req.get("cmd")
            if cmd == "rule":
                reply = self.handle_rule_request(req)
            elif cmd == "register_launch":
                reply = self.handle_register_launch(req)
            elif cmd == "status":
                reply = self.handle_status_request()
            else:
                reply = ""
            if reply:
                conn.sendall((reply + "\n").encode("utf-8"))
        except Exception as exc:
            log(f"client error: {exc}")
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def run(self) -> int:
        # Acquire singleton lock (briefly retry so bspwmrc pkill+restart hands off cleanly)
        lp = lock_path()
        lp.parent.mkdir(parents=True, exist_ok=True)
        lock_fd = open(lp, "w", encoding="utf-8")
        acquired = False
        for _ in range(30):
            try:
                fcntl.flock(lock_fd.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
                break
            except BlockingIOError:
                time.sleep(0.05)
        if not acquired:
            log("Another window_origin_tracker instance is already running; exiting.")
            lock_fd.close()
            return 0
        lock_fd.write(f"{os.getpid()}\n")
        lock_fd.flush()

        # Self-pipe so SIGTERM/SIGINT wakes selectors.select() immediately (PEP 475 retries EINTR)
        wake_r, wake_w = os.pipe()
        os.set_blocking(wake_r, False)
        os.set_blocking(wake_w, False)

        def _stop(_signum: int, _frame: Any) -> None:
            self._running = False
            try:
                os.write(wake_w, b"x")
            except OSError:
                pass

        signal.signal(signal.SIGTERM, _stop)
        signal.signal(signal.SIGINT, _stop)

        sp = socket_path()
        try:
            sp.unlink()
        except FileNotFoundError:
            pass

        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        server.bind(str(sp))
        os.chmod(sp, 0o600)
        server.listen(32)
        server.setblocking(False)

        sel = selectors.DefaultSelector()
        sel.register(server, selectors.EVENT_READ, data="accept")
        sel.register(wake_r, selectors.EVENT_READ, data="wake")

        sub_proc: subprocess.Popen[bytes] | None = None
        last_prune = time.monotonic()

        try:
            while self._running:
                if sub_proc is None:
                    if not self.hydrate_from_bspwm():
                        time.sleep(0.3)
                        continue
                    sub_proc = self.start_subscribe()
                    assert sub_proc.stdout is not None
                    sel.register(sub_proc.stdout, selectors.EVENT_READ, data="sub")

                events = sel.select(timeout=5.0)
                for key, _mask in events:
                    if key.data == "wake":
                        try:
                            os.read(wake_r, 64)
                        except OSError:
                            pass
                        break
                    elif key.data == "accept":
                        while True:
                            try:
                                conn, _ = server.accept()
                            except BlockingIOError:
                                break
                            self._serve_client(conn)
                    elif key.data == "sub":
                        alive = self.drain_subscribe()
                        if not alive:
                            try:
                                sel.unregister(key.fileobj)
                            except Exception:
                                pass
                            if sub_proc is not None:
                                try:
                                    sub_proc.wait(timeout=1.0)
                                except Exception:
                                    sub_proc.kill()
                            sub_proc = None
                            self._sub_proc = None
                            if self._running:
                                log("bspc subscribe ended; reconnecting...")
                                time.sleep(0.3)

                now_mono = time.monotonic()
                if now_mono - last_prune >= 10.0:
                    self.prune()
                    last_prune = now_mono
        finally:
            sel.close()
            for fd in (wake_r, wake_w):
                try:
                    os.close(fd)
                except OSError:
                    pass
            try:
                server.close()
            except OSError:
                pass
            if sub_proc is not None:
                try:
                    sub_proc.terminate()
                    sub_proc.wait(timeout=1.0)
                except Exception:
                    try:
                        sub_proc.kill()
                    except Exception:
                        pass
            try:
                sp.unlink()
            except OSError:
                pass
            try:
                fcntl.flock(lock_fd.fileno(), fcntl.LOCK_UN)
                lock_fd.close()
            except OSError:
                pass

        return 0


def query_status() -> int:
    sp = socket_path()
    if not sp.exists():
        print("window_origin_tracker daemon is not running.", file=sys.stderr)
        return 1
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(1.0)
        s.connect(str(sp))
        s.sendall(b'{"cmd":"status"}\n')
        s.shutdown(socket.SHUT_WR)
        chunks: list[bytes] = []
        while True:
            data = s.recv(4096)
            if not data:
                break
            chunks.append(data)
    print(b"".join(chunks).decode("utf-8", "replace").strip())
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="bspwm window origin tracker daemon")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--daemon", action="store_true", help="Run the tracking daemon")
    group.add_argument("--status", action="store_true", help="Print live daemon state as JSON")
    parser.add_argument("--debug", action="store_true", help="Enable verbose debug logging")
    args = parser.parse_args()

    if args.status:
        return query_status()
    return WindowOriginDaemon(debug=args.debug).run()


if __name__ == "__main__":
    raise SystemExit(main())
