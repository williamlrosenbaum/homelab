#!/usr/bin/env bash
# Sets up nightly backups to a USB drive.
#   sudo backup/setup.sh /dev/sdX   first time: ERASES that USB drive, then sets everything up
#   sudo backup/setup.sh            later: reinstalls the schedule, leaves the drive alone
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
need_root

apt-get install -y -q sqlite3 rsync fdisk

disk=${1:-}
if [ -n "$disk" ]; then
  [ -b "$disk" ] || die "$disk is not a drive. Run: lsblk -o NAME,SIZE,TRAN,MODEL"
  [ "$(lsblk -dno TYPE "$disk")" = disk ] || die "give the whole drive (like /dev/sda), not a partition (/dev/sda1)"
  [ "$(lsblk -dno TRAN "$disk")" = usb ] || die "$disk is not a USB drive, so I won't touch it"
  labels=$(lsblk -lnpo NAME "$disk" | while read -r part; do blkid -p -s LABEL -o value "$part" || true; done)
  if grep -qx "$LABEL" <<< "$labels"; then
    echo "$disk is already the backup drive, so I'm leaving its contents alone."
  else
    [ -z "$(lsblk -no MOUNTPOINTS "$disk" | tr -d '[:space:]')" ] || die "$disk is in use (mounted), so I won't touch it"
    echo "This will ERASE everything on:"
    lsblk -o NAME,SIZE,TRAN,MODEL,LABEL "$disk"
    read -r -p "Type ERASE to continue: " answer
    [ "$answer" = ERASE ] || die "stopped, nothing was changed"
    wipefs -aq "$disk"
    echo 'type=linux' | sfdisk -q --label gpt "$disk"
    # The new partition can take a moment to appear.
    for _ in 1 2 3 4 5; do
      partx -u "$disk" 2>/dev/null || true
      udevadm settle || true
      part=$(lsblk -lnpo NAME,TYPE "$disk" | awk '$2 == "part" { print $1; exit }')
      [ -z "$part" ] || break
      sleep 1
    done
    [ -n "$part" ] || die "could not find the new partition on $disk"
    mkfs.ext4 -q -F -L "$LABEL" "$part"
    udevadm settle || true
  fi
fi

# nofail: the server still starts normally when the drive is unplugged.
mkdir -p "$MOUNT"
if ! grep -q "^LABEL=$LABEL " /etc/fstab; then
  [ -z "$(tail -c 1 /etc/fstab)" ] || echo >> /etc/fstab
  echo "LABEL=$LABEL $MOUNT ext4 defaults,noatime,nofail,x-systemd.device-timeout=15s 0 2" >> /etc/fstab
fi
systemctl daemon-reload
need_usb
chmod 700 "$MOUNT"     # backups contain passwords and keys, so only root may read them

here="$REPO/backup"
sed "s|@BACKUP_DIR@|$here|" "$here/shack-backup.service" > /etc/systemd/system/shack-backup.service
install -m 644 "$here/shack-backup.timer" /etc/systemd/system/shack-backup.timer
install -m 755 "$here/login-message.sh" /etc/update-motd.d/99-shack-backup
systemctl daemon-reload
systemctl enable --now shack-backup.timer

echo "Running the first backup..."
if ! systemctl start shack-backup.service; then
  journalctl -u shack-backup -n 30 --no-pager
  die "the first backup failed. The messages above say why."
fi
journalctl -u shack-backup -n 15 --no-pager -o cat
echo
ls -lh "$MOUNT/daily"
systemctl list-timers shack-backup.timer --no-pager
echo "All set."
