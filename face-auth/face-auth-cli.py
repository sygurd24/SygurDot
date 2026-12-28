#!/usr/bin/env python3
"""CLI tool for enrolling, testing, and managing hardened local IR facial unlock."""

from __future__ import annotations

import argparse
import ctypes
import getpass
import hmac
import os
import pwd
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional

# Prefer root-isolated /opt/face-auth venv when installed, else user venv
OPT_VENV_DIR = Path("/opt/face-auth/venv")
USER_VENV_DIR = Path.home() / ".local" / "share" / "face-auth" / "venv"
VENV_DIR = OPT_VENV_DIR if (OPT_VENV_DIR / "bin" / "python").exists() else USER_VENV_DIR
VENV_PY = VENV_DIR / "bin" / "python"
if VENV_PY.exists() and Path(sys.prefix).resolve() != VENV_DIR.resolve():
    os.execv(str(VENV_PY), [str(VENV_PY), str(Path(__file__).resolve()), *sys.argv[1:]])

# Import matching sibling face_engine.py first (works both in /opt/face-auth and repo checkout)
_SCRIPT_DIR = Path(__file__).resolve().parent
if (_SCRIPT_DIR / "face_engine.py").exists():
    sys.path.insert(0, str(_SCRIPT_DIR))
elif (Path("/opt/face-auth/face_engine.py")).exists():
    sys.path.insert(0, "/opt/face-auth")

import numpy as np  # noqa: E402
from face_engine import (  # noqa: E402
    FaceEngine,
    detect_ir_device,
    is_user_enabled,
    is_valid_username,
    load_embeddings,
    migrate_legacy_embeddings,
    open_ir_camera,
    prepare_ir_frame,
    save_embeddings,
    user_data_dir,
    user_embeddings_path,
    user_enabled_file,
    user_keyring_cred_path,
    verify_live,
)

SOCK_PATH = Path("/run/face-auth/face-auth.sock")


def resolve_target_user(explicit_user: Optional[str]) -> str:
    if explicit_user:
        if not is_valid_username(explicit_user):
            raise SystemExit(f"Error: usuario inválido o inexistente: {explicit_user!r}")
        return explicit_user
    sudo_user = os.environ.get("SUDO_USER", "").strip()
    if sudo_user and sudo_user != "root" and is_valid_username(sudo_user):
        return sudo_user
    return pwd.getpwuid(os.getuid()).pw_name


def daemon_query(cmd: str) -> Optional[str]:
    if not SOCK_PATH.exists():
        return None
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(12.0)
            s.connect(str(SOCK_PATH))
            s.sendall((cmd + "\n").encode("utf-8"))
            return s.recv(512).decode("utf-8", errors="ignore").strip()
    except OSError:
        return None


def has_full_tpm2() -> bool:
    if not shutil.which("systemd-analyze"):
        return False
    try:
        proc = subprocess.run(
            ["systemd-analyze", "has-tpm2", "--quiet"],
            capture_output=True,
            timeout=5.0,
            check=False,
        )
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def verify_linux_password(username: str, password: str) -> Optional[bool]:
    """Verify password against /etc/shadow via libcrypt (supports yescrypt on Debian 13)."""
    shadow_path = Path("/etc/shadow")
    try:
        lines = shadow_path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return None

    stored_hash = None
    for line in lines:
        parts = line.split(":")
        if len(parts) >= 2 and parts[0] == username:
            stored_hash = parts[1]
            break

    if not stored_hash or stored_hash.startswith(("!", "*")) or "$" not in stored_hash:
        return None

    try:
        libcrypt = ctypes.CDLL("libcrypt.so.1")
        libcrypt.crypt.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
        libcrypt.crypt.restype = ctypes.c_char_p
        computed = libcrypt.crypt(password.encode("utf-8"), stored_hash.encode("utf-8"))
        if not computed:
            return None
        return hmac.compare_digest(computed.decode("utf-8", errors="ignore"), stored_hash)
    except OSError:
        return None


def cmd_enroll(target_user: str, samples: int, append: bool, allow_legacy_migrate: bool = False) -> int:
    if os.geteuid() != 0:
        print("Por seguridad, registrar o modificar rostros requiere permisos de administrador:")
        user_flag = f" --user {target_user}" if target_user != pwd.getpwuid(os.getuid()).pw_name else ""
        print(f"  sudo face-auth enroll{user_flag}{' --append' if append else ''}")
        return 1

    if allow_legacy_migrate:
        migrate_legacy_embeddings(target_user)
    emb_path = user_embeddings_path(target_user)

    print(f"Cargando modelos ONNX (buffalo_sc) para usuario '{target_user}'...")
    engine = FaceEngine()

    existing = load_embeddings(emb_path) if append else None
    collected: list[np.ndarray] = []

    ir_dev = detect_ir_device()
    if not ir_dev:
        print("Error: no se detectó ninguna cámara infrarroja (GREY/Y800) en /dev/video*.", file=sys.stderr)
        return 1
    print(f"\nAbriendo cámara infrarroja ({ir_dev})...")
    print("Mira a la cámara y mueve ligeramente la cabeza (centro, un poco izq/der/arriba/abajo).")
    cap = open_ir_camera(ir_dev)
    if cap is None or not cap.isOpened():
        print(f"Error: no se pudo abrir {ir_dev}", file=sys.stderr)
        return 1

    t0 = time.monotonic()
    last_capture = 0.0
    try:
        while len(collected) < samples and (time.monotonic() - t0) < 25.0:
            ok, raw = cap.read()
            if not ok:
                time.sleep(0.02)
                continue
            frame_bgr = prepare_ir_frame(raw)
            if frame_bgr is None:
                continue

            now = time.monotonic()
            if now - last_capture < 0.18:
                continue

            res = engine.extract_embedding(frame_bgr, score_thresh=0.65, check_liveness=True)
            if res is None:
                continue
            emb, det_score, box, live_reason = res
            if emb is None:
                continue

            collected.append(emb)
            last_capture = now
            w = int(box[2] - box[0])
            h = int(box[3] - box[1])
            print(f"  [{len(collected):2d}/{samples}] Capturado (det={det_score:.2f}, tamaño={w}x{h}px, liveness={live_reason})")
    finally:
        cap.release()

    if len(collected) < 5:
        print("Error: no se capturaron suficientes rostros válidos. Intenta frente a la cámara.", file=sys.stderr)
        return 1

    arr = np.stack(collected, axis=0)
    sim_matrix = arr @ arr.T
    mean_self_sim = float((sim_matrix.sum() - len(collected)) / max(len(collected) * (len(collected) - 1), 1))

    if existing is not None and existing.size > 0:
        arr = np.concatenate([existing, arr], axis=0)

    save_embeddings(arr, emb_path)
    daemon_query(f"RELOAD {target_user}")
    print(f"\nRegistro completado: {len(arr)} muestras guardadas en {emb_path} (root:root 0600)")
    print(f"Consistencia interna: {mean_self_sim:.3f}")

    lightdm_pam = Path("/etc/pam.d/lightdm")
    if (
        lightdm_pam.exists()
        and "pam_face_auth.so" in lightdm_pam.read_text(errors="ignore")
        and not user_keyring_cred_path(target_user).is_file()
    ):
        print(
            f"\nSugerencia: para desbloquear login.keyring automáticamente en LightDM, ejecuta:\n"
            f"  sudo face-auth keyring-sync --user {target_user}"
        )
    return 0


def cmd_keyring_sync(target_user: str, skip_verify: bool) -> int:
    if os.geteuid() != 0:
        print("Sellado de keyring requiere permisos de administrador:")
        print(f"  sudo face-auth keyring-sync --user {target_user}")
        return 1

    if not shutil.which("systemd-creds"):
        print("Error: 'systemd-creds' no está disponible en el sistema.", file=sys.stderr)
        return 1

    # Ensure host credential secret exists before encrypting
    if not Path("/var/lib/systemd/credential.secret").exists():
        subprocess.run(["systemd-creds", "setup"], check=False, capture_output=True)

    print(f"Sellado seguro de login.keyring para usuario '{target_user}'.")
    pw = getpass.getpass(f"Contraseña de inicio de sesión para '{target_user}': ")
    if not pw:
        print("Error: la contraseña no puede estar vacía.", file=sys.stderr)
        return 1

    if not skip_verify:
        verified = verify_linux_password(target_user, pw)
        if verified is False:
            print(
                "Error: la contraseña no coincide con tu contraseña de Linux.\n"
                "Si tu login.keyring usa una contraseña distinta a propósito, reintenta con --skip-verify.",
                file=sys.stderr,
            )
            return 1
        if verified is None:
            pw2 = getpass.getpass("Confirma la contraseña: ")
            if not hmac.compare_digest(pw, pw2):
                print("Error: las contraseñas no coinciden.", file=sys.stderr)
                return 1

    udir = user_data_dir(target_user)
    udir.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(udir.parent, 0o700)
    udir.mkdir(parents=True, exist_ok=True)
    os.chmod(udir, 0o700)

    cred_path = user_keyring_cred_path(target_user)
    tmp_path = cred_path.with_suffix(".tmp.cred")
    cred_name = f"face-auth-keyring-{target_user}"
    use_tpm2 = has_full_tpm2()

    encrypt_cmd = ["systemd-creds", "encrypt", f"--name={cred_name}"]
    if use_tpm2:
        # Bind to hardware TPM 2.0 Storage Primary Key + persistent OS host key
        # (--tpm2-pcrs= avoids unexpected lockout on BIOS/firmware updates while staying hardware-bound)
        encrypt_cmd += ["--with-key=auto", "--tpm2-pcrs="]
    else:
        encrypt_cmd += ["--with-key=host"]
    encrypt_cmd += ["-", str(tmp_path)]

    pw_bytes = pw.encode("utf-8")
    try:
        # Remove any stale tmp file before systemd-creds encrypt (which uses O_CREAT|O_EXCL)
        tmp_path.unlink(missing_ok=True)
        enc = subprocess.run(
            encrypt_cmd,
            input=pw_bytes,
            capture_output=True,
            timeout=10.0,
            check=False,
        )
        if enc.returncode != 0:
            err = enc.stderr.decode("utf-8", errors="ignore").strip()
            print(f"Error al cifrar credencial con systemd-creds: {err}", file=sys.stderr)
            return 1

        os.chown(tmp_path, 0, 0)
        os.chmod(tmp_path, 0o600)

        # Roundtrip self-test on tmp_path BEFORE atomically replacing any existing working cred
        dec = subprocess.run(
            ["systemd-creds", "decrypt", "--newline=no", f"--name={cred_name}", str(tmp_path), "-"],
            capture_output=True,
            timeout=10.0,
            check=False,
        )
        if dec.returncode != 0 or not hmac.compare_digest(dec.stdout, pw_bytes):
            err = dec.stderr.decode("utf-8", errors="ignore").strip()
            print(f"Error en verificación de descifrado: {err or 'roundtrip mismatch'}", file=sys.stderr)
            return 1

        os.replace(tmp_path, cred_path)
    finally:
        tmp_path.unlink(missing_ok=True)

    mode_label = "TPM 2.0 + host key (host+tpm2)" if use_tpm2 else "host key únicamente (sin TPM 2.0)"
    print(f"Keyring sellado y verificado correctamente en {cred_path} (root:root 0600).")
    print(f"Protección activa: {mode_label}")
    print("Nota: si cambias tu contraseña de Linux con 'passwd', vuelve a ejecutar 'sudo face-auth keyring-sync'.")
    return 0


def cmd_keyring_clear(target_user: str) -> int:
    if os.geteuid() != 0:
        print("Eliminar la credencial sellada requiere permisos de administrador:")
        print(f"  sudo face-auth keyring-clear --user {target_user}")
        return 1

    cred_path = user_keyring_cred_path(target_user)
    if cred_path.exists():
        cred_path.unlink()
        print(f"Credencial de keyring eliminada: {cred_path}")
    else:
        print(f"No había credencial de keyring configurada para '{target_user}'.")
    return 0


def cmd_test(target_user: str, via_daemon: bool) -> int:
    if via_daemon:
        t0 = time.monotonic()
        resp = daemon_query(f"VERIFY {target_user}")
        elapsed = int((time.monotonic() - t0) * 1000)
        if resp is None:
            print("Error: el servicio face-auth.service no está respondiendo en /run/face-auth/face-auth.sock", file=sys.stderr)
            return 1
        print(f"Daemon ({target_user}) -> {resp} (tiempo total cliente+daemon: {elapsed} ms)")
        return 0 if resp.startswith("OK") else 1

    emb_path = user_embeddings_path(target_user)
    enrolled = load_embeddings(emb_path)
    if enrolled is None or enrolled.size == 0:
        print("No hay rostro registrado (o requiere sudo para lectura directa).", file=sys.stderr)
        return 1
    engine = FaceEngine()
    matched, score, ms, reason = verify_live(engine, enrolled)
    print(f"Directo ({target_user}) -> {'OK' if matched else 'FAIL'} ({reason}) score={score:.3f} ms={ms}")
    return 0 if matched else 1


def cmd_status(target_user: str) -> int:
    enabled = is_user_enabled(target_user)
    emb_path = user_embeddings_path(target_user)
    pam_i3lock_ok = Path("/etc/pam.d/i3lock").exists() and "pam_face_auth.so" in Path("/etc/pam.d/i3lock").read_text(errors="ignore")
    pam_lightdm_ok = Path("/etc/pam.d/lightdm").exists() and "pam_face_auth.so" in Path("/etc/pam.d/lightdm").read_text(errors="ignore")
    daemon_resp = daemon_query(f"STATUS {target_user}")

    keyring_ok = False
    if daemon_resp and "keyring=1" in daemon_resp:
        keyring_ok = True
    elif os.geteuid() == 0:
        keyring_ok = user_keyring_cred_path(target_user).is_file()

    tpm_ok = has_full_tpm2()

    print(f"Usuario:      {target_user}")
    print(f"Estado:       {'ACTIVADO' if enabled else 'DESACTIVADO'}")
    print(f"Almacén:      {emb_path} (aislado root:root 0600)")
    print(f"Daemon:       {daemon_resp or 'DETENIDO'}")
    print(f"PAM i3lock:   {'INSTALADO (/etc/pam.d/i3lock)' if pam_i3lock_ok else 'PENDIENTE'}")
    print(f"PAM LightDM:  {'INSTALADO (/etc/pam.d/lightdm, auto + fallback)' if pam_lightdm_ok else 'NO CONFIGURADO'}")
    print(f"TPM 2.0:      {'ACTIVO (hardware)' if tpm_ok else 'NO DISPONIBLE (usará host key)'}")
    print(f"Keyring auto: {'CONFIGURADO (login.keyring se desbloquea al entrar)' if keyring_ok else 'PENDIENTE (ejecuta: sudo face-auth keyring-sync)'}")
    return 0


def cmd_toggle(target_user: str, state: str) -> int:
    flag = user_enabled_file(target_user)
    if flag is None:
        print(f"Error: no se pudo resolver el home de '{target_user}'.", file=sys.stderr)
        return 1

    pw = pwd.getpwnam(target_user)
    dropped = False
    try:
        # Drop effective privileges when invoked as root so user-home symlinks cannot
        # be abused to overwrite/chown arbitrary system files and ~/.config keeps user ownership.
        if os.geteuid() == 0 and pw.pw_uid != 0:
            os.setegid(pw.pw_gid)
            os.seteuid(pw.pw_uid)
            dropped = True
        flag.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(flag), os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o644)
        try:
            os.write(fd, f"{state}\n".encode("utf-8"))
        finally:
            os.close(fd)
    except OSError as exc:
        print(f"Error al actualizar {flag}: {exc}", file=sys.stderr)
        return 1
    finally:
        if dropped:
            os.seteuid(0)
            os.setegid(0)

    print(f"Reconocimiento facial IR ({target_user}): {'ACTIVADO' if state == 'on' else 'DESACTIVADO'}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Hardened local IR facial unlock manager")
    sub = parser.add_subparsers(dest="command", required=True)

    p_enr = sub.add_parser("enroll", help="Registrar rostro usando la cámara IR (requiere sudo)")
    p_enr.add_argument("-u", "--user", default=None, help="Usuario Linux destino (default: usuario actual)")
    p_enr.add_argument("-n", "--samples", type=int, default=15, help="Número de capturas (default: 15)")
    p_enr.add_argument("--append", action="store_true", help="Agregar muestras a las ya guardadas (ej. con lentes)")

    p_test = sub.add_parser("test", help="Probar reconocimiento y medir velocidad")
    p_test.add_argument("-u", "--user", default=None, help="Usuario Linux destino")
    p_test.add_argument("--direct", action="store_true", help="Probar sin pasar por el daemon")

    p_st = sub.add_parser("status", help="Ver estado del servicio, PAM, TPM2 y keyring")
    p_st.add_argument("-u", "--user", default=None, help="Usuario Linux destino")

    p_en = sub.add_parser("enable", help="Activar desbloqueo facial")
    p_en.add_argument("-u", "--user", default=None, help="Usuario Linux destino")

    p_dis = sub.add_parser("disable", help="Desactivar desbloqueo facial")
    p_dis.add_argument("-u", "--user", default=None, help="Usuario Linux destino")

    p_rst = sub.add_parser("reset-lockout", help="Reiniciar contador de intentos fallidos")
    p_rst.add_argument("-u", "--user", default=None, help="Usuario Linux destino")

    p_ks = sub.add_parser("keyring-sync", help="Sellar clave de login.keyring con TPM 2.0 para LightDM (requiere sudo)")
    p_ks.add_argument("-u", "--user", default=None, help="Usuario Linux destino")
    p_ks.add_argument("--skip-verify", action="store_true", help="No verificar contra /etc/shadow (solo si tu keyring usa otra clave)")

    p_kc = sub.add_parser("keyring-clear", help="Eliminar credencial sellada de login.keyring (requiere sudo)")
    p_kc.add_argument("-u", "--user", default=None, help="Usuario Linux destino")

    args = parser.parse_args()
    target_user = resolve_target_user(getattr(args, "user", None))

    if args.command == "enroll":
        return cmd_enroll(target_user, args.samples, args.append, allow_legacy_migrate=(args.user is None))
    if args.command == "test":
        return cmd_test(target_user, not args.direct)
    if args.command == "status":
        return cmd_status(target_user)
    if args.command == "enable":
        return cmd_toggle(target_user, "on")
    if args.command == "disable":
        return cmd_toggle(target_user, "off")
    if args.command == "reset-lockout":
        print(daemon_query(f"RESET_LOCKOUT {target_user}") or "Daemon no disponible")
        return 0
    if args.command == "keyring-sync":
        return cmd_keyring_sync(target_user, args.skip_verify)
    if args.command == "keyring-clear":
        return cmd_keyring_clear(target_user)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
