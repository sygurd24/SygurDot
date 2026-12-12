#!/usr/bin/env python3
"""Portable X11 RandR, Reverse PRIME, and bspwm multi-monitor manager.

Designed for SygurDot across single-GPU (Intel/AMD/NVIDIA) and hybrid-GPU
(AMD+NVIDIA / Intel+NVIDIA Reverse PRIME) setups without hardcoding output names
or requiring udev DRM events (which NVIDIA X11 drivers without nvidia-drm.modeset=1
do not emit to /sys/class/drm).

Usage:
  monitor-manager --apply [--force] [--no-reload]
  monitor-manager --watch
  monitor-manager --status [--json]
  monitor-manager --set-mode {extend,mirror,external-only,internal-only}
  monitor-manager --set-position {right,left,above,below}
  monitor-manager --set-scale {auto|FLOAT} [--monitor KEY_OR_OUTPUT]
  monitor-manager --set-primary {auto|OUTPUT}
"""

from __future__ import annotations

import argparse
import ctypes
from dataclasses import dataclass, field
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import select
import shutil
import signal
import subprocess
import sys
import time
from typing import Any

CONFIG_DIR = Path.home() / ".config/dotfiles"
CONFIG_FILE = CONFIG_DIR / "monitors.json"
RUNTIME_DIR = Path(os.environ.get("XDG_RUNTIME_DIR") or "/tmp")
WATCH_LOCK_FILE = RUNTIME_DIR / f"monitor-manager-watch-{os.getuid()}.lock"
APPLY_LOCK_FILE = RUNTIME_DIR / f"monitor-manager-apply-{os.getuid()}.lock"
LOG_FILE = RUNTIME_DIR / "monitor-manager.log"

PRIMARY_DESKTOPS = [
    "I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X",
    "F1", "F2", "F3", "F4", "F5", "F6", "F7", "F8", "F9", "F10", "F11", "F12",
]
EXTERNAL_DESKTOP_SETS = [
    ["1", "2", "3", "4", "5"],
    ["6", "7", "8", "9", "10"],
]

VALID_MODES = ("extend", "mirror", "external-only", "internal-only")
VALID_POSITIONS = ("right", "left", "above", "below")
INTERNAL_PREFIX_RE = re.compile(r"^(eDP|LVDS|DSI)", re.IGNORECASE)

DEFAULT_CONFIG: dict[str, Any] = {
    "mode": "extend",
    "position": "right",
    "primary": "auto",
    "auto_scale": False,
    "default_external_scale": None,
    "external_polybar": True,
    "monitors": {},
}


def log(msg: str) -> None:
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] {msg}\n"
    try:
        if LOG_FILE.exists() and LOG_FILE.stat().st_size > 200_000:
            lines = LOG_FILE.read_text(errors="replace").splitlines()[-200:]
            LOG_FILE.write_text("\n".join(lines) + "\n")
        with open(LOG_FILE, "a", encoding="utf-8") as fh:
            fh.write(line)
    except OSError:
        pass


def run_cmd(args: list[str], timeout: float = 10.0) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env.setdefault("DISPLAY", ":0")
    return subprocess.run(
        args,
        capture_output=True,
        text=True,
        timeout=timeout,
        env=env,
    )


def load_config() -> dict[str, Any]:
    cfg = {
        "mode": DEFAULT_CONFIG["mode"],
        "position": DEFAULT_CONFIG["position"],
        "primary": DEFAULT_CONFIG["primary"],
        "auto_scale": DEFAULT_CONFIG["auto_scale"],
        "default_external_scale": DEFAULT_CONFIG["default_external_scale"],
        "external_polybar": DEFAULT_CONFIG["external_polybar"],
        "monitors": {},
    }
    if CONFIG_FILE.exists():
        try:
            raw = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                if raw.get("mode") in VALID_MODES:
                    cfg["mode"] = raw["mode"]
                if raw.get("position") in VALID_POSITIONS:
                    cfg["position"] = raw["position"]
                if isinstance(raw.get("primary"), str) and raw["primary"].strip():
                    cfg["primary"] = raw["primary"].strip()
                if isinstance(raw.get("auto_scale"), bool):
                    cfg["auto_scale"] = raw["auto_scale"]
                if isinstance(raw.get("external_polybar"), bool):
                    cfg["external_polybar"] = raw["external_polybar"]
                des = raw.get("default_external_scale")
                if isinstance(des, (int, float)) and 0.5 <= float(des) <= 3.0:
                    cfg["default_external_scale"] = round(float(des), 3)
                if isinstance(raw.get("monitors"), dict):
                    cfg["monitors"] = raw["monitors"]
        except (OSError, json.JSONDecodeError) as exc:
            log(f"Warning: failed reading {CONFIG_FILE}: {exc}")
    return cfg


def save_config(cfg: dict[str, Any]) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cfg, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(CONFIG_FILE)


# ---------------------------------------------------------------------------
# EDID & XRandR Discovery
# ---------------------------------------------------------------------------


def parse_edid(hex_str: str) -> tuple[str, str]:
    """Return (stable_key, human_label) from raw EDID hex string."""
    cleaned = re.sub(r"[^0-9a-fA-F]", "", hex_str)
    if len(cleaned) < 256:
        return ("", "")
    try:
        data = bytes.fromhex(cleaned[:256])
    except ValueError:
        return ("", "")
    if data[:8] != b"\x00\xff\xff\xff\xff\xff\xff\x00":
        return ("", "")

    # 3-letter PNP manufacturer ID (bytes 8..9 big-endian, 5 bits per char)
    mfg_raw = (data[8] << 8) | data[9]
    c1 = chr(((mfg_raw >> 10) & 0x1F) + 64)
    c2 = chr(((mfg_raw >> 5) & 0x1F) + 64)
    c3 = chr((mfg_raw & 0x1F) + 64)
    mfg = f"{c1}{c2}{c3}" if all("A" <= c <= "Z" for c in (c1, c2, c3)) else "UNK"
    prod = f"{data[11]:02X}{data[10]:02X}"

    model_name = ""
    for offset in (54, 72, 90, 108):
        block = data[offset : offset + 18]
        if block[0:4] == b"\x00\x00\x00\xfc":
            text = block[5:18].split(b"\n", 1)[0].decode("ascii", errors="ignore").strip()
            if text:
                model_name = text
                break

    if model_name:
        key = f"{mfg}:{model_name}"
        label = f"{model_name} ({mfg})"
    else:
        digest = hashlib.sha1(data[:128]).hexdigest()[:8]
        key = f"{mfg}:{prod}:{digest}"
        label = f"{mfg} {prod}"
    return (key, label)


@dataclass
class ModeInfo:
    width: int
    height: int
    rate: float
    is_current: bool = False
    is_preferred: bool = False


@dataclass
class OutputInfo:
    name: str
    connected: bool
    is_primary: bool = False
    crtc: int | None = None
    possible_crtcs: list[int] = field(default_factory=list)
    is_reverse_prime: bool = False
    active_w: int = 0
    active_h: int = 0
    pos_x: int = 0
    pos_y: int = 0
    scale_x: float = 1.0
    scale_y: float = 1.0
    mm_w: int = 0
    mm_h: int = 0
    edid_hex: str = ""
    edid_key: str = ""
    edid_label: str = ""
    modes: list[ModeInfo] = field(default_factory=list)

    @property
    def is_internal(self) -> bool:
        return bool(INTERNAL_PREFIX_RE.match(self.name))

    @property
    def preferred_mode(self) -> ModeInfo | None:
        for m in self.modes:
            if m.is_preferred:
                return m
        return self.modes[0] if self.modes else None

    @property
    def current_mode(self) -> ModeInfo | None:
        for m in self.modes:
            if m.is_current:
                return m
        return None

    @property
    def id_key(self) -> str:
        return self.edid_key or self.name

    @property
    def display_name(self) -> str:
        if self.edid_label:
            return f"{self.name} — {self.edid_label}"
        return self.name


def query_providers() -> list[dict[str, Any]]:
    """Parse `xrandr --listproviders`."""
    try:
        res = run_cmd(["xrandr", "--listproviders"])
    except (OSError, subprocess.SubprocessError):
        return []
    if res.returncode != 0:
        return []

    providers: list[dict[str, Any]] = []
    pat = re.compile(
        r"^Provider\s+(\d+):\s+id:\s+(0x[0-9a-fA-F]+)\s+cap:\s+0x[0-9a-fA-F]+,\s+"
        r"(.*?)\s+crtcs:\s+(\d+)\s+outputs:\s+(\d+)\s+associated providers:\s+(\d+)\s+name:(.*)$"
    )
    for line in res.stdout.splitlines():
        m = pat.match(line.strip())
        if not m:
            continue
        caps = [c.strip() for c in m.group(3).split(",") if c.strip()]
        providers.append(
            {
                "index": int(m.group(1)),
                "id": m.group(2),
                "caps": caps,
                "crtcs": int(m.group(4)),
                "outputs": int(m.group(5)),
                "associated": int(m.group(6)),
                "name": m.group(7).strip(),
            }
        )
    return providers


def ensure_reverse_prime() -> bool:
    """Bind unassociated Sink Output providers (e.g. NVIDIA-G0) to primary Source Output.

    Safe no-op on single-GPU systems or when Xorg already auto-bound GPU screens.
    Returns True if a new provider binding was established.
    """
    providers = query_providers()
    if len(providers) < 2:
        return False

    source = None
    for p in providers:
        if "Source Output" in p["caps"]:
            source = p
            break
    if not source:
        return False

    changed = False
    for p in providers:
        if p["id"] == source["id"]:
            continue
        if "Sink Output" in p["caps"] and p["outputs"] > 0 and p["associated"] == 0:
            log(f"Binding Reverse PRIME sink {p['name']} ({p['id']}) -> source {source['name']} ({source['id']})")
            res = run_cmd(["xrandr", "--setprovideroutputsource", p["id"], source["id"]])
            if res.returncode == 0:
                changed = True
            else:
                log(f"setprovideroutputsource failed: {res.stderr.strip()}")
    if changed:
        time.sleep(0.2)
    return changed


def query_outputs() -> list[OutputInfo]:
    """Parse `xrandr --verbose` into structured OutputInfo objects."""
    res = run_cmd(["xrandr", "--verbose"])
    if res.returncode != 0:
        raise RuntimeError(f"xrandr --verbose failed: {res.stderr.strip()}")

    outputs: list[OutputInfo] = []
    cur: OutputInfo | None = None
    in_edid = False
    transform_row = 0
    pending_mode: ModeInfo | None = None

    out_re = re.compile(
        r"^(\S+)\s+(connected|disconnected)(?:\s+(primary))?"
        r"(?:\s+(\d+)x(\d+)\+(\d+)\+(\d+))?.*?(?:(\d+)mm\s+x\s+(\d+)mm)?\s*$"
    )
    mode_re = re.compile(r"^\s{2}(\d+)x(\d+)\s+\(0x[0-9a-fA-F]+\)(.*)$")
    v_clock_re = re.compile(r"^\s+v:.*clock\s+([\d.]+)Hz")

    for line in res.stdout.splitlines():
        if line.startswith("Screen "):
            continue

        if not line.startswith((" ", "\t")):
            in_edid = False
            transform_row = 0
            pending_mode = None
            m = out_re.match(line)
            if not m:
                cur = None
                continue
            cur = OutputInfo(
                name=m.group(1),
                connected=(m.group(2) == "connected"),
                is_primary=bool(m.group(3)),
                active_w=int(m.group(4)) if m.group(4) else 0,
                active_h=int(m.group(5)) if m.group(5) else 0,
                pos_x=int(m.group(6)) if m.group(6) else 0,
                pos_y=int(m.group(7)) if m.group(7) else 0,
                mm_w=int(m.group(8)) if m.group(8) else 0,
                mm_h=int(m.group(9)) if m.group(9) else 0,
            )
            outputs.append(cur)
            continue

        if cur is None:
            continue

        if in_edid:
            if line.startswith("\t\t") and re.fullmatch(r"[0-9a-fA-F]+", line.strip()):
                cur.edid_hex += line.strip()
                continue
            in_edid = False

        if transform_row > 0:
            nums = line.strip().split()
            if transform_row == 1 and len(nums) >= 3:
                try:
                    cur.scale_y = float(nums[1])
                except ValueError:
                    pass
                transform_row = 2
                continue
            transform_row = 0

        stripped = line.strip()
        if stripped.startswith("CRTC:"):
            val = stripped.split(":", 1)[1].strip()
            try:
                cur.crtc = int(val)
            except ValueError:
                cur.crtc = None
            continue

        if stripped.startswith("CRTCs:"):
            vals = stripped.split(":", 1)[1].strip().split()
            cur.possible_crtcs = [int(v) for v in vals if v.isdigit()]
            continue

        if stripped.startswith("Transform:"):
            nums = stripped.split(":", 1)[1].strip().split()
            if len(nums) >= 3:
                try:
                    cur.scale_x = float(nums[0])
                except ValueError:
                    pass
                transform_row = 1
            continue

        if stripped == "EDID:":
            in_edid = True
            continue

        mm = mode_re.match(line)
        if mm:
            flags = mm.group(3)
            pending_mode = ModeInfo(
                width=int(mm.group(1)),
                height=int(mm.group(2)),
                rate=0.0,
                is_current=("*current" in flags),
                is_preferred=("+preferred" in flags),
            )
            cur.modes.append(pending_mode)
            continue

        if pending_mode is not None:
            vm = v_clock_re.match(line)
            if vm:
                try:
                    pending_mode.rate = float(vm.group(1))
                except ValueError:
                    pass
                pending_mode = None

    # Identify outputs owned by Sink-Only (Reverse PRIME) providers via CRTC ranges
    sink_only_crtcs: set[int] = set()
    crtc_cursor = 0
    for p in query_providers():
        count = p.get("crtcs", 0)
        caps = p.get("caps", [])
        if "Sink Output" in caps and "Source Output" not in caps:
            sink_only_crtcs.update(range(crtc_cursor, crtc_cursor + count))
        crtc_cursor += count

    for o in outputs:
        if o.edid_hex:
            o.edid_key, o.edid_label = parse_edid(o.edid_hex)
        if o.possible_crtcs and any(c in sink_only_crtcs for c in o.possible_crtcs):
            o.is_reverse_prime = True

    return outputs


def output_sort_key(o: OutputInfo) -> tuple[int, str]:
    name = o.name.upper()
    if name.startswith("HDMI"):
        rank = 0
    elif name.startswith(("DP", "DISPLAYPORT")):
        rank = 1
    elif name.startswith("DVI"):
        rank = 2
    elif name.startswith("VGA"):
        rank = 3
    else:
        rank = 4
    return (rank, o.name)


def pick_primary_and_externals(
    outputs: list[OutputInfo], cfg: dict[str, Any]
) -> tuple[OutputInfo | None, list[OutputInfo]]:
    connected = [o for o in outputs if o.connected and o.preferred_mode is not None]
    if not connected:
        return (None, [])

    pref = cfg.get("primary", "auto")
    primary: OutputInfo | None = None
    if pref and pref != "auto":
        for o in connected:
            if o.name == pref or o.id_key == pref:
                primary = o
                break

    if primary is None:
        internals = [o for o in connected if o.is_internal]
        if internals:
            primary = internals[0]
    if primary is None:
        primaries = [o for o in connected if o.is_primary]
        if primaries:
            primary = primaries[0]
    if primary is None:
        primary = connected[0]

    externals = sorted(
        [o for o in connected if o.name != primary.name],
        key=output_sort_key,
    )
    return (primary, externals)


def compute_external_scale(
    primary: OutputInfo, ext: OutputInfo, cfg: dict[str, Any]
) -> tuple[float, str]:
    """Return (scale, source_reason) for an external monitor."""
    # CRITICAL: Under X11, NVIDIA Reverse PRIME Sink Outputs ignore RandR CRTC
    # transform matrices and scan out only the top-left WxH region at 1:1,
    # cropping Polybar and windows off-screen if scale != 1.0.
    if ext.is_reverse_prime:
        return (1.0, "reverse-prime-native")

    mon_cfg = cfg.get("monitors", {})
    for key in (ext.edid_key, ext.name):
        if key and isinstance(mon_cfg.get(key), dict):
            val = mon_cfg[key].get("scale")
            if isinstance(val, (int, float)) and 0.5 <= float(val) <= 3.0:
                return (round(float(val), 3), "saved")

    default_ext = cfg.get("default_external_scale")
    if isinstance(default_ext, (int, float)) and 0.5 <= float(default_ext) <= 3.0:
        return (round(float(default_ext), 3), "default")

    if cfg.get("auto_scale", False):
        pm = primary.preferred_mode
        em = ext.preferred_mode
        if pm and em and pm.height >= 1000 and em.height < 900:
            ratio = pm.height / float(em.height)
            rounded = round(ratio * 20.0) / 20.0
            clamped = max(1.15, min(1.50, rounded))
            return (round(clamped, 2), "auto")

    return (1.0, "native")


def find_common_mirror_mode(
    primary: OutputInfo, externals: list[OutputInfo]
) -> tuple[int, int] | None:
    """Return largest (W, H) resolution supported by primary and all externals."""
    common = {(m.width, m.height) for m in primary.modes}
    for ext in externals:
        common &= {(m.width, m.height) for m in ext.modes}
    if not common:
        return None
    return max(common, key=lambda wh: (wh[0] * wh[1], wh[0]))


def pick_rate_for_size(output: OutputInfo, w: int, h: int) -> float:
    matches = [m for m in output.modes if m.width == w and m.height == h]
    if not matches:
        return 0.0
    pref = next((m for m in matches if m.is_preferred), None)
    if pref:
        return pref.rate
    return max(matches, key=lambda m: m.rate).rate


# ---------------------------------------------------------------------------
# bspwm, Wallpaper & Polybar Integration
# ---------------------------------------------------------------------------


def bspwm_available() -> bool:
    if not shutil.which("bspc"):
        return False
    try:
        return run_cmd(["bspc", "query", "-M"], timeout=3.0).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def get_bspwm_dump() -> dict[str, Any] | None:
    try:
        res = run_cmd(["bspc", "wm", "-d"], timeout=3.0)
        if res.returncode == 0:
            return json.loads(res.stdout)
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        pass
    return None


def migrate_windows_from_monitor(src_monitor: str, dst_monitor: str) -> None:
    """Move all windows off src_monitor onto dst_monitor before disabling it."""
    if not bspwm_available() or src_monitor == dst_monitor:
        return
    res = run_cmd(["bspc", "query", "-N", "-m", src_monitor, "-n", ".window"])
    if res.returncode != 0:
        return
    nodes = [line.strip() for line in res.stdout.splitlines() if line.strip()]
    if not nodes:
        return
    log(f"Migrating {len(nodes)} window(s) from {src_monitor} -> {dst_monitor}")
    for nid in nodes:
        run_cmd(["bspc", "node", nid, "-d", f"{dst_monitor}:focused"])


def sanitize_desktop_name(raw: str) -> str:
    """Clean a custom bspwm desktop name so it is safe for bspc and Polybar."""
    cleaned = re.sub(r"[:%{}\"'\\\r\n\t]+", "", raw).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned[:32]


def desired_external_desktop_name(
    ext: OutputInfo | None,
    ext_name: str,
    ext_index: int,
    total_externals: int,
    cfg: dict[str, Any],
    used_names: set[str],
) -> str:
    mon_cfg = cfg.get("monitors", {})
    keys = [ext.edid_key, ext.name] if ext is not None else [ext_name]
    chosen = ""
    for key in keys:
        if key and isinstance(mon_cfg.get(key), dict):
            custom = mon_cfg[key].get("desktop_name")
            if isinstance(custom, str) and custom.strip():
                chosen = sanitize_desktop_name(custom)
                if chosen:
                    break
    if not chosen:
        chosen = "Desktop" if total_externals <= 1 else f"Desktop {ext_index + 1}"

    candidate = chosen
    suffix = 2
    while candidate in used_names:
        candidate = f"{chosen} {suffix}"
        suffix += 1
    used_names.add(candidate)
    return candidate


def sync_bspwm(
    primary_name: str,
    active_externals: list[str],
    outputs_by_name: dict[str, OutputInfo] | None = None,
) -> None:
    """Ensure bspwm monitor order, clean desktop layout, and hotplug cleanup."""
    if not bspwm_available():
        return

    run_cmd(["bspc", "config", "remove_disabled_monitors", "true"])
    run_cmd(["bspc", "config", "remove_unplugged_monitors", "true"])
    run_cmd(["bspc", "config", "merge_overlapping_monitors", "true"])

    dump = get_bspwm_dump()
    if not dump:
        return

    monitors = dump.get("monitors", [])
    mon_names = [m["name"] for m in monitors]
    if not mon_names:
        return

    cfg = load_config()
    ext_polybar = bool(cfg.get("external_polybar", True))
    outputs_map = outputs_by_name or {}

    # Ensure primary monitor exists in bspwm (e.g. external-only uses first active)
    effective_primary = primary_name if primary_name in mon_names else mon_names[0]
    effective_externals = [n for n in active_externals if n in mon_names and n != effective_primary]
    for n in mon_names:
        if n != effective_primary and n not in effective_externals:
            effective_externals.append(n)

    # Keep primary as Monitor #1 so Super+1..0 (^1..^10) and Super+F1..F12 (^11..^22)
    # always target the primary monitor deterministically.
    desired_order = [effective_primary, *effective_externals]
    if len(desired_order) > 1 and mon_names != desired_order:
        run_cmd(["bspc", "wm", "-O", *desired_order])

    # Refresh state after ordering
    dump = get_bspwm_dump()
    if not dump:
        return

    # Build target desktop assignment per monitor:
    # - Primary monitor keeps I..X + F1..F12
    # - Each external monitor gets a single clean desktop ("Desktop", or "Desktop 1", "Desktop 2",
    #   or the user's custom name saved in ~/.config/dotfiles/monitors.json)
    used_names = set(PRIMARY_DESKTOPS)
    targets: dict[str, list[str]] = {effective_primary: list(PRIMARY_DESKTOPS)}
    for idx, ext_name in enumerate(effective_externals):
        ext_info = outputs_map.get(ext_name)
        desk_name = desired_external_desktop_name(
            ext_info, ext_name, idx, len(effective_externals), cfg, used_names
        )
        targets[ext_name] = [desk_name]

    # 1. Ensure primary monitor owns all PRIMARY_DESKTOPS
    mon_desks: dict[str, list[dict[str, Any]]] = {
        m["name"]: m.get("desktops", []) for m in dump.get("monitors", [])
    }
    existing_by_name: dict[str, tuple[str, int]] = {}
    for m_name, d_list in mon_desks.items():
        for d in d_list:
            existing_by_name[d["name"]] = (m_name, d["id"])

    missing_primary: list[str] = []
    for d_name in PRIMARY_DESKTOPS:
        owner_info = existing_by_name.get(d_name)
        if owner_info is None:
            missing_primary.append(d_name)
        elif owner_info[0] != effective_primary:
            run_cmd(["bspc", "desktop", str(owner_info[1]), "-m", effective_primary])
            existing_by_name[d_name] = (effective_primary, owner_info[1])
    if missing_primary:
        run_cmd(["bspc", "monitor", effective_primary, "-a", *missing_primary])
        for d_name in missing_primary:
            run_cmd(["bspc", "desktop", d_name, "-l", "tiled"])

    # 2. Configure each external monitor with its single target desktop name
    #    (in-place rename preserves all windows and layouts seamlessly!)
    dump = get_bspwm_dump()
    if dump:
        primary_set = set(PRIMARY_DESKTOPS)
        for m in dump.get("monitors", []):
            m_name = m["name"]
            if m_name == effective_primary:
                continue
            target_name = targets[m_name][0]
            desks = m.get("desktops", [])
            if not desks:
                run_cmd(["bspc", "monitor", m_name, "-a", target_name])
                run_cmd(["bspc", "desktop", target_name, "-l", "tiled"])
                continue

            # Pick the desktop to keep/rename on this external monitor
            keep = next((d for d in desks if d["name"] == target_name), None)
            if keep is None:
                focused_id = m.get("focusedDesktopId")
                keep = next((d for d in desks if d["id"] == focused_id and d["name"] not in primary_set), None)
            if keep is None:
                keep = next((d for d in desks if d["name"] not in primary_set), desks[0])

            keep_id = str(keep["id"])
            if keep["name"] != target_name:
                # If target_name already exists empty on primary (stale from prior disconnect), remove it first
                stale = next(
                    (
                        d
                        for pm in dump.get("monitors", [])
                        if pm["name"] == effective_primary
                        for d in pm.get("desktops", [])
                        if d["name"] == target_name and d.get("root") is None
                    ),
                    None,
                )
                if stale is not None:
                    run_cmd(["bspc", "desktop", str(stale["id"]), "-r"])
                run_cmd(["bspc", "desktop", keep_id, "-n", target_name])

            # Consolidate any extra desktops on this external monitor (e.g. old 1..5) into keep_id
            for d in desks:
                if d["id"] == keep["id"] or d["name"] in primary_set:
                    continue
                d_id = str(d["id"])
                nodes_res = run_cmd(["bspc", "query", "-N", "-d", d_id, "-n", ".window"])
                for nid in nodes_res.stdout.splitlines():
                    nid = nid.strip()
                    if nid:
                        run_cmd(["bspc", "node", nid, "-d", keep_id])
                run_cmd(["bspc", "desktop", d_id, "-r"])

    # 3. Clean up empty stale external desktops (Desktop, Desktop N, old 1..10, E*-*)
    #    that may have drifted onto primary after an external display was unplugged.
    dump = get_bspwm_dump()
    if dump:
        legacy_ext = {d for s in EXTERNAL_DESKTOP_SETS for d in s}
        saved_custom_names: set[str] = set()
        for entry in cfg.get("monitors", {}).values():
            if isinstance(entry, dict) and isinstance(entry.get("desktop_name"), str):
                s = sanitize_desktop_name(entry["desktop_name"])
                if s:
                    saved_custom_names.add(s)
        for m in dump.get("monitors", []):
            m_name = m["name"]
            wanted_set = set(targets.get(m_name, []))
            desks = m.get("desktops", [])
            remaining = len(desks)
            for d in desks:
                d_name = d["name"]
                if remaining <= 1:
                    break
                is_stale_ext = (
                    d_name == "Desktop"
                    or bool(re.fullmatch(r"Desktop \d+", d_name))
                    or d_name in legacy_ext
                    or d_name in saved_custom_names
                    or bool(re.fullmatch(r"E\d+-\d+", d_name))
                )
                if is_stale_ext and d_name not in wanted_set and d.get("root") is None:
                    run_cmd(["bspc", "desktop", str(d["id"]), "-r"])
                    remaining -= 1

    # 4. Enforce deterministic desktop order per monitor and per-monitor top_padding
    dump = get_bspwm_dump()
    if dump:
        for m in dump.get("monitors", []):
            m_name = m["name"]
            cur_list = [d["name"] for d in m.get("desktops", [])]
            wanted = targets.get(m_name)
            if wanted:
                ordered = [d for d in wanted if d in cur_list] + [d for d in cur_list if d not in wanted]
                if ordered != cur_list:
                    run_cmd(["bspc", "monitor", m_name, "-o", *ordered])
            if m_name != effective_primary:
                run_cmd(["bspc", "config", "-m", m_name, "top_padding", "37" if ext_polybar else "0"])


def _find_dynamic_wallpaper_pids() -> list[int]:
    """Find exact running dynamic_wallpaper.sh script PIDs (never matching bash -c wrappers)."""
    pids: list[int] = []
    my_uid = os.getuid()
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            if entry.stat().st_uid != my_uid:
                continue
            raw = (entry / "cmdline").read_bytes()
        except OSError:
            continue
        parts = [p.decode("utf-8", errors="ignore") for p in raw.split(b"\x00") if p]
        if len(parts) >= 2 and os.path.basename(parts[0]) in ("sh", "bash") and parts[1].endswith("/dynamic_wallpaper.sh"):
            pids.append(int(entry.name))
        elif len(parts) >= 1 and parts[0].endswith("/dynamic_wallpaper.sh"):
            pids.append(int(entry.name))
    return pids


def repaint_wallpaper() -> None:
    """Repaint the active wallpaper across all screens immediately."""
    state = Path("/tmp/current_wallpaper_state")
    if state.exists() and shutil.which("feh"):
        img = state.read_text(errors="ignore").strip()
        if img and Path(img).is_file():
            run_cmd(["feh", "--bg-fill", "--no-fehbg", img])
            return
    for pid in _find_dynamic_wallpaper_pids():
        try:
            os.kill(pid, signal.SIGUSR2)
        except OSError:
            pass


def reload_polybar() -> None:
    launch = Path.home() / ".config/polybar/launch.sh"
    if launch.exists():
        try:
            # Wait for launch.sh to finish (it backgrounds Polybar with disown and exits quickly),
            # preventing defunct [bash] zombies under the long-running --watch daemon.
            run_cmd([str(launch)], timeout=15.0)
        except Exception as exc:
            log(f"reload_polybar failed: {exc}")


# ---------------------------------------------------------------------------
# Layout Planner & Applicator
# ---------------------------------------------------------------------------


@dataclass
class PlannedOutput:
    output: OutputInfo
    enabled: bool
    primary: bool = False
    mode_w: int = 0
    mode_h: int = 0
    rate: float = 60.0
    pos_x: int = 0
    pos_y: int = 0
    scale_x: float = 1.0
    scale_y: float = 1.0
    scale_from: tuple[int, int] | None = None
    scale_source: str = "native"


def plan_layout(
    outputs: list[OutputInfo], cfg: dict[str, Any]
) -> tuple[OutputInfo | None, list[PlannedOutput]]:
    primary, externals = pick_primary_and_externals(outputs, cfg)
    if primary is None or primary.preferred_mode is None:
        return (None, [])

    mode = cfg.get("mode", "extend")
    position = cfg.get("position", "right")

    # Safety fallback: never disable the only connected display
    if mode == "external-only" and not externals:
        mode = "extend"

    pm = primary.preferred_mode
    plans: list[PlannedOutput] = []

    if mode == "internal-only" or not externals:
        plans.append(
            PlannedOutput(
                output=primary,
                enabled=True,
                primary=True,
                mode_w=pm.width,
                mode_h=pm.height,
                rate=pm.rate,
                pos_x=0,
                pos_y=0,
                scale_x=1.0,
                scale_y=1.0,
            )
        )
        for ext in externals:
            plans.append(PlannedOutput(output=ext, enabled=False))

    elif mode == "external-only":
        plans.append(PlannedOutput(output=primary, enabled=False))
        cursor_x = 0
        for idx, ext in enumerate(externals):
            em = ext.preferred_mode
            assert em is not None
            sc, src = compute_external_scale(primary, ext, cfg)
            eff_w = math.ceil(em.width * sc)
            plans.append(
                PlannedOutput(
                    output=ext,
                    enabled=True,
                    primary=(idx == 0),
                    mode_w=em.width,
                    mode_h=em.height,
                    rate=em.rate,
                    pos_x=cursor_x,
                    pos_y=0,
                    scale_x=sc,
                    scale_y=sc,
                    scale_source=src,
                )
            )
            cursor_x += eff_w

    elif mode == "mirror":
        has_rp = any(ext.is_reverse_prime for ext in externals)
        common_wh = find_common_mirror_mode(primary, externals) if has_rp else None
        if has_rp and common_wh is not None:
            mw, mh = common_wh
            plans.append(
                PlannedOutput(
                    output=primary,
                    enabled=True,
                    primary=True,
                    mode_w=mw,
                    mode_h=mh,
                    rate=pick_rate_for_size(primary, mw, mh),
                    pos_x=0,
                    pos_y=0,
                    scale_x=1.0,
                    scale_y=1.0,
                )
            )
            for ext in externals:
                plans.append(
                    PlannedOutput(
                        output=ext,
                        enabled=True,
                        primary=False,
                        mode_w=mw,
                        mode_h=mh,
                        rate=pick_rate_for_size(ext, mw, mh),
                        pos_x=0,
                        pos_y=0,
                        scale_x=1.0,
                        scale_y=1.0,
                        scale_source="mirror-native",
                    )
                )
        else:
            plans.append(
                PlannedOutput(
                    output=primary,
                    enabled=True,
                    primary=True,
                    mode_w=pm.width,
                    mode_h=pm.height,
                    rate=pm.rate,
                    pos_x=0,
                    pos_y=0,
                    scale_x=1.0,
                    scale_y=1.0,
                )
            )
            for ext in externals:
                em = ext.preferred_mode
                assert em is not None
                if ext.is_reverse_prime:
                    plans.append(
                        PlannedOutput(
                            output=ext,
                            enabled=True,
                            primary=False,
                            mode_w=em.width,
                            mode_h=em.height,
                            rate=em.rate,
                            pos_x=0,
                            pos_y=0,
                            scale_x=1.0,
                            scale_y=1.0,
                            scale_source="reverse-prime-native",
                        )
                    )
                else:
                    sx = pm.width / float(em.width)
                    sy = pm.height / float(em.height)
                    plans.append(
                        PlannedOutput(
                            output=ext,
                            enabled=True,
                            primary=False,
                            mode_w=em.width,
                            mode_h=em.height,
                            rate=em.rate,
                            pos_x=0,
                            pos_y=0,
                            scale_x=sx,
                            scale_y=sy,
                            scale_from=(pm.width, pm.height),
                            scale_source="mirror",
                        )
                    )

    else:  # extend
        ext_specs: list[tuple[OutputInfo, ModeInfo, float, str, int, int]] = []
        for ext in externals:
            em = ext.preferred_mode
            assert em is not None
            sc, src = compute_external_scale(primary, ext, cfg)
            eff_w = math.ceil(em.width * sc)
            eff_h = math.ceil(em.height * sc)
            ext_specs.append((ext, em, sc, src, eff_w, eff_h))

        total_ext_w = sum(s[4] for s in ext_specs)
        max_ext_h = max((s[5] for s in ext_specs), default=0)

        if position == "left":
            p_x, p_y = total_ext_w, 0
            cx = 0
            for ext, em, sc, src, eff_w, _ in ext_specs:
                plans.append(
                    PlannedOutput(
                        output=ext,
                        enabled=True,
                        primary=False,
                        mode_w=em.width,
                        mode_h=em.height,
                        rate=em.rate,
                        pos_x=cx,
                        pos_y=0,
                        scale_x=sc,
                        scale_y=sc,
                        scale_source=src,
                    )
                )
                cx += eff_w
            plans.insert(
                0,
                PlannedOutput(
                    output=primary,
                    enabled=True,
                    primary=True,
                    mode_w=pm.width,
                    mode_h=pm.height,
                    rate=pm.rate,
                    pos_x=p_x,
                    pos_y=p_y,
                ),
            )

        elif position == "above":
            p_x, p_y = 0, max_ext_h
            cx = 0
            for ext, em, sc, src, eff_w, eff_h in ext_specs:
                plans.append(
                    PlannedOutput(
                        output=ext,
                        enabled=True,
                        primary=False,
                        mode_w=em.width,
                        mode_h=em.height,
                        rate=em.rate,
                        pos_x=cx,
                        pos_y=max_ext_h - eff_h,
                        scale_x=sc,
                        scale_y=sc,
                        scale_source=src,
                    )
                )
                cx += eff_w
            plans.insert(
                0,
                PlannedOutput(
                    output=primary,
                    enabled=True,
                    primary=True,
                    mode_w=pm.width,
                    mode_h=pm.height,
                    rate=pm.rate,
                    pos_x=p_x,
                    pos_y=p_y,
                ),
            )

        elif position == "below":
            plans.append(
                PlannedOutput(
                    output=primary,
                    enabled=True,
                    primary=True,
                    mode_w=pm.width,
                    mode_h=pm.height,
                    rate=pm.rate,
                    pos_x=0,
                    pos_y=0,
                )
            )
            cx = 0
            for ext, em, sc, src, eff_w, _ in ext_specs:
                plans.append(
                    PlannedOutput(
                        output=ext,
                        enabled=True,
                        primary=False,
                        mode_w=em.width,
                        mode_h=em.height,
                        rate=em.rate,
                        pos_x=cx,
                        pos_y=pm.height,
                        scale_x=sc,
                        scale_y=sc,
                        scale_source=src,
                    )
                )
                cx += eff_w

        else:  # right (default)
            plans.append(
                PlannedOutput(
                    output=primary,
                    enabled=True,
                    primary=True,
                    mode_w=pm.width,
                    mode_h=pm.height,
                    rate=pm.rate,
                    pos_x=0,
                    pos_y=0,
                )
            )
            cx = pm.width
            for ext, em, sc, src, eff_w, _ in ext_specs:
                plans.append(
                    PlannedOutput(
                        output=ext,
                        enabled=True,
                        primary=False,
                        mode_w=em.width,
                        mode_h=em.height,
                        rate=em.rate,
                        pos_x=cx,
                        pos_y=0,
                        scale_x=sc,
                        scale_y=sc,
                        scale_source=src,
                    )
                )
                cx += eff_w

    # Turn off any disconnected outputs that still have an active CRTC
    planned_names = {p.output.name for p in plans}
    for o in outputs:
        if o.name not in planned_names and o.crtc is not None:
            plans.append(PlannedOutput(output=o, enabled=False))

    return (primary, plans)


def layout_matches_current(plans: list[PlannedOutput]) -> bool:
    for p in plans:
        o = p.output
        if not p.enabled:
            if o.crtc is not None:
                return False
            continue
        if o.crtc is None:
            return False
        if o.is_primary != p.primary:
            return False
        cm = o.current_mode
        if cm is None or cm.width != p.mode_w or cm.height != p.mode_h:
            return False
        if abs(o.pos_x - p.pos_x) > 2 or abs(o.pos_y - p.pos_y) > 2:
            return False
        if abs(o.scale_x - p.scale_x) > 0.025 or abs(o.scale_y - p.scale_y) > 0.025:
            return False
    return True


def build_xrandr_cmd(plans: list[PlannedOutput]) -> list[str]:
    cmd = ["xrandr"]
    for p in plans:
        cmd.extend(["--output", p.output.name])
        if not p.enabled:
            cmd.append("--off")
            continue
        cmd.extend(["--mode", f"{p.mode_w}x{p.mode_h}"])
        if p.rate > 0:
            cmd.extend(["--rate", f"{p.rate:.2f}"])
        cmd.extend(["--pos", f"{p.pos_x}x{p.pos_y}"])
        if p.scale_from is not None:
            cmd.extend(["--scale-from", f"{p.scale_from[0]}x{p.scale_from[1]}"])
        else:
            cmd.extend(["--scale", f"{p.scale_x:g}x{p.scale_y:g}"])
        if p.primary:
            cmd.append("--primary")
    return cmd


def apply_layout(force: bool = False, reload_ui: bool = True) -> dict[str, Any]:
    with open(APPLY_LOCK_FILE, "w", encoding="utf-8") as lock_fh:
        fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX)

        ensure_reverse_prime()
        cfg = load_config()
        outputs = query_outputs()
        primary, plans = plan_layout(outputs, cfg)
        if primary is None or not plans:
            log("No connected outputs detected.")
            return {"changed": False, "error": "no_outputs"}

        # Determine the primary active monitor for window rescue & bspwm ordering
        active_plans = [p for p in plans if p.enabled]
        if not active_plans:
            log("Safety guard prevented disabling all monitors.")
            return {"changed": False, "error": "safety_guard"}

        active_primary = next((p.output.name for p in active_plans if p.primary), active_plans[0].output.name)
        active_externals = [p.output.name for p in active_plans if p.output.name != active_primary]

        needs_xrandr = force or not layout_matches_current(plans)
        if needs_xrandr:
            # Rescue windows from any output being disabled
            for p in plans:
                if not p.enabled and p.output.crtc is not None:
                    migrate_windows_from_monitor(p.output.name, active_primary)

            cmd = build_xrandr_cmd(plans)
            log("Executing: " + " ".join(cmd))
            res = run_cmd(cmd, timeout=12.0)
            if res.returncode != 0:
                log(f"xrandr failed ({res.returncode}): {res.stderr.strip()} — falling back to safe primary mode")
                fallback = [
                    "xrandr",
                    "--output", primary.name,
                    "--auto",
                    "--primary",
                    "--scale", "1x1",
                    "--pos", "0x0",
                ]
                run_cmd(fallback, timeout=10.0)
                active_primary = primary.name
                active_externals = []
            time.sleep(0.25)

        outputs_by_name = {o.name: o for o in outputs}
        sync_bspwm(active_primary, active_externals, outputs_by_name)

        if reload_ui and needs_xrandr:
            repaint_wallpaper()
            reload_polybar()

        return {
            "changed": needs_xrandr,
            "primary": active_primary,
            "externals": active_externals,
            "mode": cfg.get("mode", "extend"),
            "position": cfg.get("position", "right"),
        }


# ---------------------------------------------------------------------------
# Zero-CPU X11 RandR Hotplug Watcher
# ---------------------------------------------------------------------------


def topology_signature(outputs: list[OutputInfo]) -> tuple[Any, ...]:
    return tuple(
        (
            o.name,
            o.connected,
            (o.preferred_mode.width, o.preferred_mode.height) if o.preferred_mode else None,
            o.edid_key,
            o.crtc is not None if not o.connected else None,
        )
        for o in outputs
    )


class _StopWatcher(Exception):
    pass


def watch_randr() -> int:
    lock_fh = open(WATCH_LOCK_FILE, "w", encoding="utf-8")
    locked = False
    for _ in range(10):
        try:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            locked = True
            break
        except OSError:
            time.sleep(0.05)
    if not locked:
        lock_fh.close()
        return 0

    stop_requested = False

    def handle_signal(_signum: int, _frame: Any) -> None:
        nonlocal stop_requested
        stop_requested = True
        raise _StopWatcher()

    signal.signal(signal.SIGTERM, handle_signal)
    signal.signal(signal.SIGINT, handle_signal)

    try:
        x11 = ctypes.CDLL("libX11.so.6")
        xrandr = ctypes.CDLL("libXrandr.so.2")
    except OSError as exc:
        log(f"libX11/libXrandr unavailable ({exc}); falling back to light polling.")
        return watch_polling(lambda: stop_requested)

    x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
    x11.XOpenDisplay.restype = ctypes.c_void_p
    x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
    x11.XDefaultRootWindow.restype = ctypes.c_ulong
    x11.XConnectionNumber.argtypes = [ctypes.c_void_p]
    x11.XConnectionNumber.restype = ctypes.c_int
    x11.XPending.argtypes = [ctypes.c_void_p]
    x11.XPending.restype = ctypes.c_int
    x11.XNextEvent.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    x11.XNextEvent.restype = ctypes.c_int
    x11.XFlush.argtypes = [ctypes.c_void_p]
    x11.XCloseDisplay.argtypes = [ctypes.c_void_p]

    xrandr.XRRQueryExtension.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_int),
        ctypes.POINTER(ctypes.c_int),
    ]
    xrandr.XRRQueryExtension.restype = ctypes.c_int
    xrandr.XRRSelectInput.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int]

    dpy = x11.XOpenDisplay(None)
    if not dpy:
        log("XOpenDisplay returned NULL; exiting watcher.")
        return 1

    ev_base = ctypes.c_int()
    err_base = ctypes.c_int()
    if not xrandr.XRRQueryExtension(dpy, ctypes.byref(ev_base), ctypes.byref(err_base)):
        x11.XCloseDisplay(dpy)
        return watch_polling(lambda: stop_requested)

    root = x11.XDefaultRootWindow(dpy)
    # RRScreenChangeNotifyMask (1 << 0) | RROutputChangeNotifyMask (1 << 2)
    xrandr.XRRSelectInput(dpy, root, 0x01 | 0x04)
    x11.XFlush(dpy)

    fd = x11.XConnectionNumber(dpy)
    ev_buf = (ctypes.c_char * 256)()
    last_sig = topology_signature(query_outputs())
    cooldown_until = 0.0
    log("RandR hotplug watcher started.")

    try:
        while not stop_requested:
            ready, _, _ = select.select([fd], [], [], 2.0)
            if not ready:
                continue

            got_event = False
            while x11.XPending(dpy) > 0:
                x11.XNextEvent(dpy, ev_buf)
                got_event = True

            if not got_event:
                # Socket closed / EOF
                break

            # Debounce bursty hotplug/EDID events
            debounce_end = time.monotonic() + 0.6
            while time.monotonic() < debounce_end and not stop_requested:
                rem = max(0.05, debounce_end - time.monotonic())
                r2, _, _ = select.select([fd], [], [], rem)
                if r2:
                    while x11.XPending(dpy) > 0:
                        x11.XNextEvent(dpy, ev_buf)

            if time.monotonic() < cooldown_until:
                continue

            try:
                cur_outputs = query_outputs()
            except Exception as exc:
                log(f"query_outputs error during event: {exc}")
                continue

            cur_sig = topology_signature(cur_outputs)
            cfg = load_config()
            _, plans = plan_layout(cur_outputs, cfg)
            mismatch = not layout_matches_current(plans)

            if cur_sig != last_sig or (mismatch and any(o.connected and o.crtc is None for o in cur_outputs)):
                log("RandR topology change detected; reconciling layout.")
                try:
                    apply_layout(force=False, reload_ui=True)
                    last_sig = topology_signature(query_outputs())
                    cooldown_until = time.monotonic() + 1.5
                except Exception as exc:
                    log(f"apply_layout error during hotplug: {exc}")
            else:
                last_sig = cur_sig
    except _StopWatcher:
        pass
    finally:
        try:
            x11.XCloseDisplay(dpy)
        except Exception:
            pass
        lock_fh.close()
    return 0


def watch_polling(should_stop: Any) -> int:
    last_sig = topology_signature(query_outputs())
    try:
        while not should_stop():
            time.sleep(3.0)
            try:
                cur = query_outputs()
                sig = topology_signature(cur)
                if sig != last_sig:
                    apply_layout(force=False, reload_ui=True)
                    last_sig = topology_signature(query_outputs())
            except Exception as exc:
                log(f"Polling watcher error: {exc}")
    except _StopWatcher:
        pass
    return 0


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------


def build_status() -> dict[str, Any]:
    cfg = load_config()
    providers = query_providers()
    outputs = query_outputs()
    primary, externals = pick_primary_and_externals(outputs, cfg)
    used_names = set(PRIMARY_DESKTOPS)
    ext_desktop_names: dict[str, str] = {}
    for idx, ext in enumerate(externals):
        ext_desktop_names[ext.name] = desired_external_desktop_name(
            ext, ext.name, idx, len(externals), cfg, used_names
        )
    items = []
    for o in outputs:
        if not o.connected:
            continue
        pm = o.preferred_mode
        cm = o.current_mode
        computed_scale = (1.0, "primary")
        if primary and o.name != primary.name:
            computed_scale = compute_external_scale(primary, o, cfg)
        items.append(
            {
                "name": o.name,
                "id_key": o.id_key,
                "label": o.display_name,
                "internal": o.is_internal,
                "is_primary": o.is_primary,
                "active": o.crtc is not None,
                "active_geometry": f"{o.active_w}x{o.active_h}+{o.pos_x}+{o.pos_y}" if o.crtc is not None else "off",
                "preferred_mode": f"{pm.width}x{pm.height}@{pm.rate:.2f}Hz" if pm else "",
                "current_mode": f"{cm.width}x{cm.height}@{cm.rate:.2f}Hz" if cm else "",
                "scale": round(o.scale_x, 2),
                "configured_scale": computed_scale[0],
                "scale_source": computed_scale[1],
                "reverse_prime": o.is_reverse_prime,
                "desktop_name": ext_desktop_names.get(o.name, ""),
                "mm": [o.mm_w, o.mm_h],
            }
        )
    return {
        "config": cfg,
        "providers": providers,
        "primary": primary.name if primary else None,
        "externals": [e.name for e in externals],
        "monitors": items,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="SygurDot portable X11 multi-monitor manager")
    parser.add_argument("--apply", action="store_true", help="Apply monitor layout and sync bspwm")
    parser.add_argument("--force", action="store_true", help="Force xrandr re-application even if layout matches")
    parser.add_argument("--no-reload", action="store_true", help="Skip wallpaper/Polybar reload (used by bspwmrc startup)")
    parser.add_argument("--watch", action="store_true", help="Run X11 RandR hotplug watcher daemon")
    parser.add_argument("--status", "--list", dest="status", action="store_true", help="Show connected monitors and providers")
    parser.add_argument("--json", dest="as_json", action="store_true", help="Output JSON for --status")
    parser.add_argument("--set-mode", choices=VALID_MODES, help="Set layout mode and apply")
    parser.add_argument("--set-position", choices=VALID_POSITIONS, help="Set external monitor position and apply")
    parser.add_argument("--set-scale", help="Set external scale ('auto' or float 0.5..3.0) and apply")
    parser.add_argument("--monitor", help="Target monitor EDID key or output name for --set-scale")
    parser.add_argument("--set-primary", help="Set primary monitor ('auto' or output name) and apply")
    parser.add_argument(
        "--set-external-polybar",
        choices=("on", "off", "toggle"),
        help="Show or hide Polybar on external monitors",
    )
    parser.add_argument(
        "--set-desktop-name",
        help="Rename an external monitor's desktop (use 'default' or '' to restore default)",
    )
    args = parser.parse_args(argv)

    if args.watch:
        return watch_randr()

    changed_cfg = False
    reload_polybar_only = False
    sync_bspwm_only = False
    cfg = load_config()

    if args.set_mode:
        cfg["mode"] = args.set_mode
        changed_cfg = True

    if args.set_position:
        cfg["position"] = args.set_position
        changed_cfg = True

    if args.set_primary:
        cfg["primary"] = args.set_primary
        changed_cfg = True

    if args.set_external_polybar:
        if args.set_external_polybar == "toggle":
            cfg["external_polybar"] = not bool(cfg.get("external_polybar", True))
        else:
            cfg["external_polybar"] = (args.set_external_polybar == "on")
        reload_polybar_only = True

    if args.set_desktop_name is not None:
        outputs = query_outputs()
        _, externals = pick_primary_and_externals(outputs, cfg)
        target_key = ""
        if args.monitor:
            match = next((o for o in externals if o.name == args.monitor or o.id_key == args.monitor), None)
            target_key = match.id_key if match else args.monitor
        elif externals:
            target_key = externals[0].id_key
        if not target_key:
            print("No external monitor connected to rename.", file=sys.stderr)
            return 1
        raw_name = args.set_desktop_name.strip()
        if not raw_name or raw_name.lower() == "default":
            if isinstance(cfg["monitors"].get(target_key), dict):
                cfg["monitors"][target_key].pop("desktop_name", None)
                if not cfg["monitors"][target_key]:
                    cfg["monitors"].pop(target_key, None)
        else:
            clean = sanitize_desktop_name(raw_name)
            if not clean or clean in PRIMARY_DESKTOPS:
                print(f"Invalid or reserved desktop name: '{raw_name}'.", file=sys.stderr)
                return 2
            entry = cfg["monitors"].setdefault(target_key, {})
            entry["desktop_name"] = clean
        sync_bspwm_only = True

    if args.set_scale is not None:
        raw_val = args.set_scale.strip().lower()
        outputs = query_outputs()
        _, externals = pick_primary_and_externals(outputs, cfg)
        target_outputs = (
            [o for o in externals if o.name == args.monitor or o.id_key == args.monitor]
            if args.monitor
            else externals
        )
        target_keys = [args.monitor] if args.monitor else [e.id_key for e in externals]

        if raw_val in ("auto", "native"):
            cfg["auto_scale"] = (raw_val == "auto")
            cfg["default_external_scale"] = None
            for k in target_keys:
                if isinstance(cfg["monitors"].get(k), dict):
                    cfg["monitors"][k].pop("scale", None)
                    if not cfg["monitors"][k]:
                        cfg["monitors"].pop(k, None)
        else:
            try:
                sc = round(float(raw_val), 3)
                if not (0.5 <= sc <= 3.0):
                    raise ValueError("out of range")
            except ValueError:
                print(f"Invalid scale '{args.set_scale}'. Use 'auto', 'native', or a number between 0.5 and 3.0.", file=sys.stderr)
                return 2
            if abs(sc - 1.0) > 0.01 and target_outputs and all(o.is_reverse_prime for o in target_outputs):
                log("Ignored scale != 1.0 on Reverse PRIME output (would crop display); keeping 1.0x native.")
                print(
                    "Note: Reverse PRIME outputs (NVIDIA-G0) scan out 1:1 in X11 and crop scaled framebuffers; keeping 1.0x native.",
                    file=sys.stderr,
                )
                sc = 1.0
            if target_keys:
                for k in target_keys:
                    entry = cfg["monitors"].setdefault(k, {})
                    entry["scale"] = sc
            else:
                cfg["default_external_scale"] = sc
        changed_cfg = True

    if changed_cfg:
        save_config(cfg)
        result = apply_layout(force=True, reload_ui=not args.no_reload)
        if args.as_json:
            print(json.dumps(result))
        return 0

    if reload_polybar_only:
        save_config(cfg)
        result = apply_layout(force=False, reload_ui=False)
        if not args.no_reload:
            reload_polybar()
        result["external_polybar"] = cfg["external_polybar"]
        if args.as_json:
            print(json.dumps(result))
        return 0

    if sync_bspwm_only:
        save_config(cfg)
        result = apply_layout(force=False, reload_ui=False)
        if args.as_json:
            print(json.dumps(result))
        return 0

    if args.apply:
        result = apply_layout(force=args.force, reload_ui=not args.no_reload)
        if args.as_json:
            print(json.dumps(result))
        return 0

    if args.status or len(sys.argv) == 1:
        st = build_status()
        if args.as_json:
            print(json.dumps(st, indent=2))
            return 0
        print(
            f"Mode: {st['config']['mode']} | Position: {st['config']['position']} | "
            f"External Polybar: {'on' if st['config'].get('external_polybar', True) else 'off'}"
        )
        print("Providers:")
        for p in st["providers"]:
            print(f"  [{p['index']}] {p['name']} ({p['id']}) caps={','.join(p['caps'])} assoc={p['associated']}")
        print("Connected monitors:")
        for m in st["monitors"]:
            role = "PRIMARY" if m["is_primary"] else "EXTERNAL"
            rp = " [Reverse PRIME]" if m.get("reverse_prime") else ""
            print(
                f"  - {m['label']} [{role}]{rp} geom={m['active_geometry']} "
                f"pref={m['preferred_mode']} scale={m['scale']}x ({m['scale_source']})"
            )
        return 0

    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (FileNotFoundError, RuntimeError) as exc:
        log(f"Fatal error: {exc}")
        print(f"monitor-manager: {exc}", file=sys.stderr)
        raise SystemExit(1)
