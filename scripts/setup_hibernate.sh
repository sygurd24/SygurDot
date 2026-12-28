#!/bin/bash
set -euo pipefail

export PATH="/usr/sbin:/sbin:$PATH"

echo ">>> Setting up Hibernation (Suspend-to-Disk)..."

# Require root
if [ "$(id -u)" -ne 0 ]; then
    echo "Error: run this script with sudo (root)." >&2
    exit 1
fi

# Detect RAM
TOTAL_RAM_KB=$(awk '/^MemTotal:/ {print $2}' /proc/meminfo)
TOTAL_RAM_GB=$(( (TOTAL_RAM_KB + 1048575) / 1048576 ))
RECOMMENDED_SWAP=$((TOTAL_RAM_GB + 1))

echo "Detected RAM: ~${TOTAL_RAM_GB}GB"
echo "For hibernation, swap size should be at least equal to RAM size."
echo "Recommended: ${RECOMMENDED_SWAP}GB"

USER_SWAP=""
if [ -t 0 ]; then
    read -r -p "Enter desired swap size in GB (default: ${RECOMMENDED_SWAP}): " USER_SWAP || USER_SWAP=""
fi
SWAP_SIZE="${USER_SWAP:-$RECOMMENDED_SWAP}"

if [[ ! "$SWAP_SIZE" =~ ^[1-9][0-9]*$ ]]; then
    echo "Error: invalid swap size '${SWAP_SIZE}'. Enter a positive integer in GB." >&2
    exit 1
fi

echo ">>> Selected Swap Size: ${SWAP_SIZE}GB"

ROOT_FSTYPE=$(findmnt -no FSTYPE -T /)

# 1. Create Swapfile
CREATE_SWAP=true
if [ -f /swapfile ]; then
    SWAP_SIZE_HUMAN=$(du -h /swapfile | awk '{print $1}')
    echo "Existing /swapfile found (Size: ${SWAP_SIZE_HUMAN})."
    echo "If you choose 'No', the script will skip creation and use this existing file for hibernation configuration."
    confirm="n"
    if [ -t 0 ]; then
        read -r -p "Do you want to delete and recreate it? [y/N]: " confirm || confirm="n"
    fi
    if [[ ! "$confirm" =~ ^[Yy]$ ]]; then
        echo "Skipping swapfile recreation. Using existing /swapfile."
        CREATE_SWAP=false
    fi
fi

if [ "$CREATE_SWAP" = true ]; then
    # Verify enough free space BEFORE deleting any existing swapfile (accounting for space reclaimed if replacing)
    AVAIL_MB=$(df -BM --output=avail / | tail -n 1 | tr -dc '0-9')
    EXIST_MB=0
    if [ -f /swapfile ]; then
        EXIST_MB=$(du -m /swapfile | awk '{print $1}')
    fi
    NEED_MB=$((SWAP_SIZE * 1024 + 512))
    if [ $((AVAIL_MB + EXIST_MB)) -lt "$NEED_MB" ]; then
        echo "Error: insufficient disk space on / (available + current swapfile: $((AVAIL_MB + EXIST_MB)) MiB, needed: ${NEED_MB} MiB)." >&2
        exit 1
    fi

    if [ -f /swapfile ]; then
        echo "Turning off and deleting existing /swapfile..."
        swapoff /swapfile || true
        rm -f /swapfile
    fi

    echo ">>> Creating ${SWAP_SIZE}GB Swapfile (this may take a moment)..."
    if [ "$ROOT_FSTYPE" = "btrfs" ] && command -v btrfs >/dev/null 2>&1; then
        btrfs filesystem mkswapfile --size "${SWAP_SIZE}g" --uuid clear /swapfile
    else
        dd if=/dev/zero of=/swapfile bs=1M count=$((SWAP_SIZE * 1024)) status=progress
        chmod 600 /swapfile
        mkswap /swapfile
    fi
    swapon /swapfile
fi

echo ">>> Updating /etc/fstab..."
if ! grep -qE '^[[:space:]]*/swapfile[[:space:]]' /etc/fstab; then
    echo "/swapfile none swap sw 0 0" >> /etc/fstab
fi

# 2. Configure GRUB
echo ">>> Configuring GRUB..."
ROOT_UUID=$(findmnt -no UUID -T /swapfile)
if [ "$ROOT_FSTYPE" = "btrfs" ] && command -v btrfs >/dev/null 2>&1; then
    RESUME_OFFSET=$(btrfs inspect-internal map-swapfile -r /swapfile 2>/dev/null || true)
else
    # Robust colon-delimited filefrag parser (immune to large >=38GiB extents / >3.8TiB disks)
    RESUME_OFFSET=$(filefrag -v /swapfile | awk -F':' '/^[[:space:]]*0:/ {gsub(/[[:space:]]/, "", $3); sub(/\.\..*/, "", $3); print $3; exit}')
fi

if [ -z "$ROOT_UUID" ] || [[ ! "$RESUME_OFFSET" =~ ^[0-9]+$ ]]; then
    echo "Error: Could not determine valid UUID ('$ROOT_UUID') or numeric Offset ('$RESUME_OFFSET')." >&2
    exit 1
fi

echo "UUID: $ROOT_UUID"
echo "Offset: $RESUME_OFFSET"

# Safely upsert resume=UUID=... resume_offset=... on active GRUB_CMDLINE_LINUX_DEFAULT only
if [ -f /etc/default/grub ]; then
    python3 - "$ROOT_UUID" "$RESUME_OFFSET" <<'PYEOF'
import re
import sys
from pathlib import Path

root_uuid = sys.argv[1]
offset = sys.argv[2]
grub_path = Path("/etc/default/grub")
lines = grub_path.read_text(encoding="utf-8", errors="ignore").splitlines()

out = []
updated = False
for line in lines:
    m = re.match(r'^GRUB_CMDLINE_LINUX_DEFAULT="(.*)"\s*$', line)
    if m and not updated:
        tokens = [
            t for t in m.group(1).split()
            if not t.startswith("resume=") and not t.startswith("resume_offset=")
        ]
        tokens.extend([f"resume=UUID={root_uuid}", f"resume_offset={offset}"])
        out.append(f'GRUB_CMDLINE_LINUX_DEFAULT="{" ".join(tokens)}"')
        updated = True
    else:
        out.append(line)

if not updated:
    out.append(f'GRUB_CMDLINE_LINUX_DEFAULT="resume=UUID={root_uuid} resume_offset={offset}"')

grub_path.write_text("\n".join(out) + "\n", encoding="utf-8")
PYEOF
    echo ">>> Updating GRUB config..."
    update-grub
fi

# 3. Update Initramfs
echo ">>> Updating initramfs (to include resume capability)..."
mkdir -p /etc/initramfs-tools/conf.d
cat <<EOF > /etc/initramfs-tools/conf.d/resume
RESUME=UUID=$ROOT_UUID
resume_offset=$RESUME_OFFSET
EOF
update-initramfs -u

# 4. Configure Logind via systemd drop-in (idempotent, never corrupts vendor logind.conf)
echo ">>> Configuring logind to Hibernate on lid close..."
install -d -o root -g root -m 755 /etc/systemd/logind.conf.d
cat <<'EOF' > /etc/systemd/logind.conf.d/99-hibernate.conf
[Login]
HandleLidSwitch=hibernate
EOF
chmod 644 /etc/systemd/logind.conf.d/99-hibernate.conf

echo ">>> DONE! Please restart your computer to apply changes."
