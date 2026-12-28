#!/bin/bash
# Optional WhatsApp CLI setup for Debian. Run as the desktop user after install.sh.
set -euo pipefail
umask 077

log() { echo "[INFO] [wacli] $*"; }
die() { echo "[ERROR] [wacli] $*" >&2; exit 1; }

case "${1:-}" in
    -h|--help)
        echo "Uso: $0 [--install-only]"
        echo "Sin opciones: instalar, vincular por QR si hace falta y sincronizar una vez."
        echo "--install-only: instalar sin vincular ni sincronizar."
        exit 0 ;;
    ""|--install-only) ;;
    *) die "Opción desconocida. Consulta $0 --help." ;;
esac
(( $# <= 1 )) || die "Consulta $0 --help."
(( EUID != 0 )) || die "Ejecuta el script con tu usuario habitual, sin sudo."

version=0.28.0
bin_dir="$HOME/.local/bin"
binary="$bin_dir/wacli"
arch=$(dpkg --print-architecture)
# Pinned release archive and extracted executable, respectively.
case "$arch" in
    amd64)
        archive_sha=cda688e7381c047c7cb2d4ad1dcedb8f52c91ad3086ea8a5f3a7a2ba77f01e1d
        binary_sha=49a43401f33251369ef5446f2eb19a514284e0ce6f68c43986ed4fb2bf95e533 ;;
    arm64)
        archive_sha=3cd1781b70980b78e0f1086b11fed28db6193311870ccf1118520a6d87ee1521
        binary_sha=3fee43db00150a920eef4075a8dd539e2166186f68dea8829d8e154237b9974e ;;
    *) die "Arquitectura no soportada: $arch." ;;
esac

missing=()
for package in ca-certificates curl python3; do
    if [[ $(dpkg-query -W -f='${db:Status-Status}' "$package" 2>/dev/null) != installed ]]; then
        missing+=("$package")
    fi
done
if (( ${#missing[@]} )); then
    command -v sudo >/dev/null || die "Instala como root: apt install ${missing[*]}"
    log "Instalando dependencias: ${missing[*]}"
    sudo apt-get update || log "Aviso: algún repositorio apt falló al actualizar; continuando..."
    sudo apt-get install -y "${missing[@]}"
fi

matches_hash() {
    [[ $(sha256sum < "$1") == "$2  -" ]]
}

mkdir -p "$bin_dir"
if [[ -e "$binary" || -L "$binary" ]]; then
    if [[ ! -f "$binary" || -L "$binary" ]] || ! matches_hash "$binary" "$binary_sha"; then
        die "Ya existe otro archivo en $binary. Revísalo antes de sustituirlo."
    fi
    log "Binario existente verificado."
else
    # Stage on the same filesystem so an interrupted download never replaces the binary.
    tmp=$(mktemp -d "$bin_dir/.wacli.XXXXXXXX")
    trap 'rm -rf -- "$tmp"' EXIT
    url="https://github.com/openclaw/wacli/releases/download/v$version/wacli_${version}_linux_${arch}.tar.gz"
    log "Descargando wacli $version ($arch)..."
    curl -q -fsSL --proto '=https' --retry 3 --connect-timeout 15 --max-time 180 \
        -o "$tmp/release.tar.gz" "$url"
    matches_hash "$tmp/release.tar.gz" "$archive_sha" || die "SHA-256 incorrecto en la descarga."
    tar -xOzf "$tmp/release.tar.gz" ./wacli > "$tmp/wacli"
    matches_hash "$tmp/wacli" "$binary_sha" || die "SHA-256 incorrecto en el ejecutable."
    chmod 755 "$tmp/wacli"
    "$tmp/wacli" --version >/dev/null
    mv -Tn "$tmp/wacli" "$binary"
    [[ ! -e "$tmp/wacli" ]] || die "Otra instalación creó $binary. Vuelve a ejecutar el script."
    rm -rf -- "$tmp"
    trap - EXIT
fi
[[ -x "$binary" ]] || chmod 755 "$binary"
"$binary" --version
if ! [[ $(command -v wacli || true) -ef "$binary" ]]; then
    log "Para usar esta versión en tu terminal: export PATH=\"\$HOME/.local/bin:\$PATH\""
fi
[[ ${1:-} != --install-only ]] || exit 0

# Let wacli resolve its own store, including XDG and existing account settings.
# Never print the diagnostic JSON (it may contain the linked phone number).
session_state() {
    "$binary" --json doctor | python3 -c '
import json, sys
d = json.load(sys.stdin)["data"]
if d.get("store_error"):
    sys.exit("Error en el almacén de wacli: " + str(d["store_error"]))
if d["lock_held"]:
    sys.exit("El almacén está ocupado. Espera a que termine la otra operación.")
if not d["fts_enabled"]:
    sys.exit("No se pudo habilitar la búsqueda de mensajes.")
print("linked" if d["authenticated"] and not d["session_revoked"] else "unlinked")
'
}

state=$(session_state)
if [[ "$state" == unlinked ]]; then
    [[ -t 0 && -t 1 ]] || die "Binario instalado. Vuelve a ejecutar el script en una terminal para vincular WhatsApp por QR."
    log "En el teléfono abre WhatsApp → Dispositivos vinculados → Vincular un dispositivo."
    read -r -p "Pulsa Enter para mostrar el QR o Ctrl+C para salir. "
    "$binary" auth
    state=$(session_state)
    [[ "$state" == linked ]] || die "Vinculación pendiente. Vuelve a ejecutar el script."
else
    log "Sesión vinculada. Se conservan la cuenta y los alias locales."
fi

log "Sincronizando mensajes, contactos y grupos una sola vez..."
"$binary" sync --once --refresh-contacts --refresh-groups --presence-mode quiet \
    --idle-exit 10s --max-reconnect 30s ||
    die "Falló la sincronización. Comprueba la conexión y vuelve a ejecutar el script."
state=$(session_state)
[[ "$state" == linked ]] || die "Comprueba la sesión con wacli auth status."
log "WhatsApp CLI listo para usar bajo demanda. No se instaló ningún servicio."
