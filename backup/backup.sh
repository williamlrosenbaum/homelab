#!/usr/bin/env bash
# Backs up shack to the USB drive. Runs every night from shack-backup.timer.
# To run it now: sudo systemctl start shack-backup
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
need_root
need_usb
umask 077

stamp=$(date +%Y-%m-%d_%H%M%S)
work=$(mktemp -d /var/tmp/shack-backup.XXXXXX)
partial="$MOUNT/daily/.partial.tar.gz"
trap 'rm -rf "$work" "$partial"' EXIT
root="$work/shack-$stamp"
mkdir -p "$root/data" "$root/info" "$MOUNT/daily" "$MOUNT/monthly" "$STATE"

problems=0
problem() { echo "PROBLEM: $*" >&2; problems=$((problems + 1)); }

is_sqlite() { [ "$(head -c 15 "$1" 2>/dev/null | tr -d '\0')" = "SQLite format 3" ]; }

# rsync exit code 24 only means a temporary file disappeared while copying.
copy() { local rc=0; rsync -a "$@" || rc=$?; [ $rc -eq 0 ] || [ $rc -eq 24 ]; }

# Copies one service's data while it keeps running. Copying a live SQLite file directly can
# give a broken copy, so databases go through SQLite's own backup command and get checked.
save_data() {
  local service=$1 src dest file out
  src=$(data_dir "$service")
  [ -n "$src" ] || { problem "$service: no data folder found"; return; }
  dest="$root/data/$service"
  mkdir -p "$dest"
  copy --exclude '*-wal' --exclude '*-shm' --exclude '*-journal' --exclude /cache/ \
    "$src/" "$dest/" || { problem "$service: copying files failed"; return; }

  while IFS= read -r -d '' file; do
    is_sqlite "$src/$file" || continue
    out="$dest/$file"
    rm -f "$out"
    if sqlite3 "$src/$file" ".timeout 15000" ".backup '$out'" && [ -s "$out" ] &&
       [ "$(sqlite3 "$out" 'PRAGMA integrity_check;')" = ok ]; then
      chown --reference="$src/$file" "$out"
      chmod --reference="$src/$file" "$out"
      echo "$service: saved $file"
    elif [ -e "$src/$file" ]; then
      problem "$service: could not get a good copy of $file"
    fi
  done < <(cd "$dest" && find . -type f -printf '%P\0')
}

save_data gymjournal
save_data barstock
save_data zombie-scores
save_data open-webui

# The homelab folder, including the secret .env files that are not on GitHub.
copy --exclude /barstock-data/ --exclude node_modules/ "$REPO/" "$root/homelab/" ||
  problem "copying the homelab folder failed"
# Ubuntu's settings: network, firewall, SSH and so on.
copy /etc/ "$root/etc/" || problem "copying /etc failed"
ssh_dir="$(dirname "$REPO")/.ssh"
[ ! -d "$ssh_dir" ] || copy "$ssh_dir/" "$root/ssh/" || problem "copying .ssh failed"

# Handy lists for a rebuild. AI models are big and can be downloaded again, so only names are kept.
apt-mark showmanual > "$root/info/packages.txt" 2>/dev/null || true
(cd "$REPO" && docker compose exec -T ollama ollama list) \
  > "$root/info/ollama-models.txt" 2>/dev/null </dev/null || true

# Write under a temporary name, read it all back, then give it its real name, so a
# half-written file never looks like a finished backup.
tar -C "$work" --numeric-owner -czf "$partial" "shack-$stamp"
sync "$partial"
tar -tzf "$partial" > /dev/null
suffix=""
[ $problems -eq 0 ] || suffix="-incomplete"
final="$MOUNT/daily/shack-$stamp$suffix.tar.gz"
mv "$partial" "$final"
echo "wrote $final ($(du -h "$final" | cut -f1))"

# Old backups are only deleted after a fully good run.
[ $problems -eq 0 ] || die "$problems problem(s) above. The backup is incomplete."

monthly="$MOUNT/monthly/shack-${stamp:0:7}.tar.gz"
if [ ! -e "$monthly" ]; then
  cp "$final" "$monthly.partial"
  mv "$monthly.partial" "$monthly"
fi
prune() { find "$1" -maxdepth 1 -name 'shack-*.tar.gz' | sort -r | tail -n +"$(($2 + 1))" | xargs -r rm -f --; }
prune "$MOUNT/daily" "$KEEP_DAILY"
prune "$MOUNT/monthly" "$KEEP_MONTHLY"
sync -f "$MOUNT"

date +%s > "$STATE/last-success"
echo "backup finished"
