#!/usr/bin/env python3
"""Hardened system Unix-socket daemon for local IR facial verification.

Security properties:
- Designed to run as a root-isolated systemd service with read-only /opt/face-auth
  and root-only 0700/0600 per-user storage under /var/lib/face-auth/users/<user>/.
- Verifies client UID via kernel SO_PEERCRED:
  - Non-root clients may only verify/query their own Linux username.
  - Only root (uid=0, e.g. LightDM PAM) may request VERIFY_KEYRING to receive
    the hardware-TPM2-sealed login.keyring unlock secret upon live IR match.
- Unenrolled users are rejected in <0.2ms without activating the IR camera.
- Enforces per-user failed-attempt lockout (5 consecutive mismatches/spoofs -> 60s cooldown).
- Keeps buffalo_sc ONNX models pre-loaded in RAM (~65 MB, 0% CPU idle, 0% GPU).
"""

from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
import os
import pwd
import shutil
import signal
import socket
import stat
import struct
import subprocess
import threading
import time
import zipfile
from pathlib import Path
from typing import Optional

import numpy as np

from face_engine import (
    DEFAULT_REQUIRED_MATCHES,
    DEFAULT_THRESHOLD,
    DEFAULT_TOP3_THRESHOLD,
    FaceEngine,
    is_user_enabled,
    is_valid_username,
    list_enrolled_users,
    load_embeddings,
    migrate_legacy_embeddings,
    user_embeddings_path,
    user_keyring_cred_path,
    verify_live,
)


def _resolve_default_user() -> str:
    for candidate in (os.environ.get("FACE_AUTH_USER", ""), os.environ.get("SUDO_USER", "")):
        candidate = candidate.strip()
        if candidate and candidate not in ("root", "__TARGET_USER__") and is_valid_username(candidate):
            return candidate
    for entry in pwd.getpwall():
        if 1000 <= entry.pw_uid < 65534 and Path(entry.pw_dir).is_dir() and is_valid_username(entry.pw_name):
            return entry.pw_name
    return pwd.getpwuid(os.getuid()).pw_name


DEFAULT_USER = _resolve_default_user()
SOCK_PATH = Path(os.environ.get("FACE_AUTH_SOCK", "/run/face-auth/face-auth.sock"))
LEGACY_ENROLLED_MARKER = SOCK_PATH.parent / "enrolled"

MAX_CONSECUTIVE_FAILS = 5
LOCKOUT_SECONDS = 60.0

# Non-spoof reasons (e.g. nobody sitting in front of camera on LightDM auto-scan,
# or IR auto-exposure settling after hibernate) should not trigger brute-force lockout.
NON_LOCKOUT_REASONS = frozenset({
    "overexposed_warmup",
    "no_face",
    "no_ir_frames",
    "camera_open_failed",
})


def get_peer_uid(conn: socket.socket) -> Optional[int]:
    try:
        creds = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
        _pid, uid, _gid = struct.unpack("3i", creds)
        return int(uid)
    except OSError:
        return None


def decrypt_keyring_secret(username: str) -> Optional[bytes]:
    """Unseal per-user login.keyring password stored via systemd-creds (TPM2+host)."""
    try:
        cred_path = user_keyring_cred_path(username)
    except ValueError:
        return None

    try:
        st = os.lstat(cred_path)
    except OSError:
        return None

    # Enforce strict root-only regular file (anti-tampering / anti-symlink)
    if not stat.S_ISREG(st.st_mode) or st.st_uid != 0 or (st.st_mode & 0o077) != 0:
        print(f"face-auth: refusing insecure keyring credential file for user={username}", flush=True)
        return None

    systemd_creds = shutil.which("systemd-creds") or "/usr/bin/systemd-creds"
    try:
        proc = subprocess.run(
            [
                systemd_creds,
                "decrypt",
                "--newline=no",
                f"--name=face-auth-keyring-{username}",
                str(cred_path),
                "-",
            ],
            capture_output=True,
            timeout=5.0,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"face-auth: systemd-creds decrypt error for user={username}: {exc}", flush=True)
        return None

    if proc.returncode != 0 or not proc.stdout:
        print(
            f"face-auth: systemd-creds decrypt failed for user={username} (rc={proc.returncode})",
            flush=True,
        )
        return None

    return proc.stdout


class FaceAuthDaemon:
    def __init__(self) -> None:
        if os.geteuid() == 0:
            if migrate_legacy_embeddings(DEFAULT_USER):
                print(
                    f"face-auth: migrated legacy embeddings.npz to per-user storage for user={DEFAULT_USER}",
                    flush=True,
                )
        self.engine = FaceEngine()
        self.enrolled_cache: dict[str, tuple[np.ndarray, float]] = {}
        self.state_lock = threading.RLock()
        self.verify_lock = threading.Lock()
        self.running = True
        self.consecutive_fails: dict[str, int] = {}
        self.lockout_until: dict[str, float] = {}
        self._reload_all_embeddings()

    def _sync_enrolled_markers(self) -> None:
        try:
            SOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
            enrolled_users = set(list_enrolled_users())

            # Keep legacy /run/face-auth/enrolled marker synced for existing scripts (e.g. lock.sh)
            if enrolled_users:
                LEGACY_ENROLLED_MARKER.touch(exist_ok=True)
                os.chmod(LEGACY_ENROLLED_MARKER, 0o644)
            elif LEGACY_ENROLLED_MARKER.exists():
                LEGACY_ENROLLED_MARKER.unlink()

            # Sync per-user markers: /run/face-auth/enrolled.<username>
            for user in enrolled_users:
                marker = SOCK_PATH.parent / f"enrolled.{user}"
                marker.touch(exist_ok=True)
                os.chmod(marker, 0o644)

            for existing in SOCK_PATH.parent.glob("enrolled.*"):
                user = existing.name[len("enrolled.") :]
                if user not in enrolled_users:
                    existing.unlink(missing_ok=True)
        except OSError:
            pass

    def _reload_user_embeddings(self, username: str) -> Optional[np.ndarray]:
        if not is_valid_username(username):
            return None
        path = user_embeddings_path(username)
        with self.state_lock:
            if not path.is_file():
                self.enrolled_cache.pop(username, None)
                self._sync_enrolled_markers()
                return None
            try:
                st = path.stat()
                cached = self.enrolled_cache.get(username)
                if cached is not None and cached[1] == st.st_mtime:
                    return cached[0]
                embs = load_embeddings(path)
                if embs is None or embs.shape[0] == 0:
                    self.enrolled_cache.pop(username, None)
                    self._sync_enrolled_markers()
                    return None
                self.enrolled_cache[username] = (embs, st.st_mtime)
                self._sync_enrolled_markers()
                return embs
            except (OSError, ValueError, KeyError, EOFError, zipfile.BadZipFile):
                self.enrolled_cache.pop(username, None)
                return None

    def _reload_all_embeddings(self) -> int:
        total = 0
        with self.state_lock:
            active_users = set(list_enrolled_users())
            for stale in list(self.enrolled_cache.keys()):
                if stale not in active_users:
                    self.enrolled_cache.pop(stale, None)
            for user in active_users:
                embs = self._reload_user_embeddings(user)
                if embs is not None:
                    total += int(embs.shape[0])
            self._sync_enrolled_markers()
        return total

    def _remaining_lockout(self, username: str) -> int:
        with self.state_lock:
            until = self.lockout_until.get(username, 0.0)
            rem = until - time.monotonic()
            if rem > 0:
                return int(rem) + 1
            if until > 0:
                self.lockout_until[username] = 0.0
                self.consecutive_fails[username] = 0
            return 0

    def _resolve_authorized_user(self, requested: Optional[str], peer_uid: int) -> Optional[str]:
        if requested:
            if not is_valid_username(requested):
                return None
            try:
                pw = pwd.getpwnam(requested)
            except KeyError:
                return None
            if peer_uid != 0 and peer_uid != pw.pw_uid:
                return None
            return requested

        if peer_uid == 0:
            return DEFAULT_USER if is_valid_username(DEFAULT_USER) else None

        try:
            name = pwd.getpwuid(peer_uid).pw_name
        except KeyError:
            return None
        return name if is_valid_username(name) else None

    def _handle_verify(self, username: str, include_keyring: bool) -> str:
        # Unenrolled or disabled users fail fast in <0.2ms without opening the IR camera
        enrolled = self._reload_user_embeddings(username)
        if enrolled is None or enrolled.shape[0] == 0:
            return "FAIL not_enrolled\n"
        if not is_user_enabled(username):
            return "FAIL disabled\n"
        rem = self._remaining_lockout(username)
        if rem > 0:
            return f"FAIL locked_out remaining={rem}s\n"

        with self.verify_lock:
            rem = self._remaining_lockout(username)
            if rem > 0:
                return f"FAIL locked_out remaining={rem}s\n"
            enrolled = self._reload_user_embeddings(username)
            if enrolled is None or enrolled.shape[0] == 0:
                return "FAIL not_enrolled\n"

            matched, score, elapsed_ms, reason = verify_live(
                self.engine,
                enrolled,
                threshold=DEFAULT_THRESHOLD,
                top3_threshold=DEFAULT_TOP3_THRESHOLD,
                required_matches=DEFAULT_REQUIRED_MATCHES,
                timeout_sec=1.8,
            )
            if matched:
                with self.state_lock:
                    self.consecutive_fails[username] = 0
                    self.lockout_until[username] = 0.0
                if include_keyring:
                    secret = decrypt_keyring_secret(username)
                    if secret:
                        b64 = base64.b64encode(secret).decode("ascii")
                        return f"OK_KEYRING {b64}\n"
                return f"OK score={score:.3f} ms={elapsed_ms}\n"

            with self.state_lock:
                fails = self.consecutive_fails.get(username, 0)
                if reason in NON_LOCKOUT_REASONS:
                    return f"FAIL {reason} fails={fails}/{MAX_CONSECUTIVE_FAILS} score={score:.3f} ms={elapsed_ms}\n"

                fails += 1
                self.consecutive_fails[username] = fails
                if fails >= MAX_CONSECUTIVE_FAILS:
                    self.lockout_until[username] = time.monotonic() + LOCKOUT_SECONDS
                    return f"FAIL locked_out fails={fails} score={score:.3f} ms={elapsed_ms}\n"
                return f"FAIL {reason} fails={fails}/{MAX_CONSECUTIVE_FAILS} score={score:.3f} ms={elapsed_ms}\n"

    def handle_request(self, line: str, peer_uid: int) -> str:
        parts = line.strip().split()
        if not parts:
            return "FAIL empty_cmd\n"
        cmd = parts[0].upper()
        arg_user = parts[1] if len(parts) >= 2 else None

        if cmd == "PING":
            return "PONG\n"

        if cmd == "STATUS":
            user = self._resolve_authorized_user(arg_user, peer_uid)
            if user is None:
                return "FAIL unauthorized\n"
            enrolled = self._reload_user_embeddings(user)
            count = int(enrolled.shape[0]) if enrolled is not None else 0
            rem = self._remaining_lockout(user)
            fails = self.consecutive_fails.get(user, 0)
            has_keyring = int(user_keyring_cred_path(user).is_file())
            return (
                f"STATUS user={user} enabled={int(is_user_enabled(user))} enrolled={count} "
                f"keyring={has_keyring} threshold={DEFAULT_THRESHOLD:.2f} "
                f"fails={fails}/{MAX_CONSECUTIVE_FAILS} lockout={rem}s\n"
            )

        if cmd == "RELOAD":
            if arg_user:
                user = self._resolve_authorized_user(arg_user, peer_uid)
                if user is None:
                    return "FAIL unauthorized\n"
                enrolled = self._reload_user_embeddings(user)
                count = int(enrolled.shape[0]) if enrolled is not None else 0
                return f"OK user={user} enrolled={count}\n"
            if peer_uid != 0:
                user = self._resolve_authorized_user(None, peer_uid)
                if user is None:
                    return "FAIL unauthorized\n"
                enrolled = self._reload_user_embeddings(user)
                count = int(enrolled.shape[0]) if enrolled is not None else 0
                return f"OK user={user} enrolled={count}\n"
            total = self._reload_all_embeddings()
            return f"OK enrolled={total}\n"

        if cmd == "RESET_LOCKOUT":
            user = self._resolve_authorized_user(arg_user, peer_uid)
            if user is None:
                return "FAIL unauthorized\n"
            with self.state_lock:
                self.consecutive_fails[user] = 0
                self.lockout_until[user] = 0.0
            return f"OK reset user={user}\n"

        if cmd == "VERIFY":
            user = self._resolve_authorized_user(arg_user, peer_uid)
            if user is None:
                return "FAIL unauthorized\n"
            return self._handle_verify(user, include_keyring=False)

        if cmd == "VERIFY_KEYRING":
            # Only root (LightDM PAM session-child) may ever receive unsealed keyring secrets
            if peer_uid != 0 or not arg_user:
                return "FAIL unauthorized\n"
            user = self._resolve_authorized_user(arg_user, peer_uid)
            if user is None:
                return "FAIL invalid_user\n"
            return self._handle_verify(user, include_keyring=True)

        return "FAIL unknown_cmd\n"

    def _handle_client(self, conn: socket.socket) -> None:
        with conn:
            try:
                peer_uid = get_peer_uid(conn)
                if peer_uid is None:
                    conn.sendall(b"FAIL unauthorized\n")
                    return

                # Short read deadline prevents unprivileged slow-client DoS
                conn.settimeout(1.0)
                buf = bytearray()
                while len(buf) < 256:
                    chunk = conn.recv(256 - len(buf))
                    if not chunk:
                        break
                    buf.extend(chunk)
                    if b"\n" in chunk:
                        break

                if not buf:
                    return

                conn.settimeout(12.0)
                line = buf.split(b"\n", 1)[0].decode("utf-8", errors="ignore")
                resp = self.handle_request(line, peer_uid)
                conn.sendall(resp.encode("utf-8"))
            except OSError:
                pass
            except Exception as exc:
                print(f"face-auth: unexpected client error: {exc}", flush=True)
                try:
                    conn.sendall(b"FAIL internal_error\n")
                except OSError:
                    pass

    def serve(self) -> None:
        SOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(SOCK_PATH.parent, 0o755)
        if SOCK_PATH.exists():
            SOCK_PATH.unlink()

        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        os.umask(0o000)
        server.bind(str(SOCK_PATH))
        # Kernel SO_PEERCRED enforces per-user & root authorization on every request
        os.chmod(SOCK_PATH, 0o666)
        os.umask(0o077)
        server.listen(16)
        server.settimeout(1.0)

        def _stop(_sig: int, _frame: object) -> None:
            self.running = False

        if threading.current_thread() is threading.main_thread():
            signal.signal(signal.SIGTERM, _stop)
            signal.signal(signal.SIGINT, _stop)

        enrolled = list_enrolled_users()
        print(
            f"face-auth hardened daemon listening on {SOCK_PATH} "
            f"(default_user={DEFAULT_USER}, enrolled_users={enrolled})",
            flush=True,
        )
        pool = ThreadPoolExecutor(max_workers=8)
        try:
            while self.running:
                try:
                    conn, _ = server.accept()
                except socket.timeout:
                    continue
                except OSError:
                    break
                pool.submit(self._handle_client, conn)
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
            server.close()
            if SOCK_PATH.exists():
                try:
                    SOCK_PATH.unlink()
                except OSError:
                    pass


if __name__ == "__main__":
    FaceAuthDaemon().serve()
