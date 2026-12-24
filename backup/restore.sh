#!/usr/bin/env bash
# Puts one app's data back from a backup.
#   sudo backup/restore.sh gymjournal                 newest complete backup
#   sudo backup/restore.sh gymjournal /path/to.tar.gz a specific one
# Apps: gymjournal, barstock, zombie-scores, open-webui
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
need_root

service=${1:-}
case "$service" in
  gymjournal|barstock|zombie-scores|open-webui) ;;
  *) die "say which app: gymjournal, barstock, zombie-scores or open-webui" ;;
esac

archive=${2:-}
if [ -z "$archive" ]; then
  need_usb
  archive=$(find "$MOUNT/daily" -name 'shack-*.tar.gz' ! -name '*-incomplete*' | sort | tail -n 1)
fi
[ -f "$archive" ] || die "no backup found"
archive=$(realpath "$archive")

work=$(mktemp -d /var/tmp/shack-restore.XXXXXX)
trap 'rm -rf "$work"' EXIT
echo "Unpacking $(basename "$archive")..."
tar -C "$work" --numeric-owner -xzf "$archive" --wildcards "*/data/$service"
src=$(echo "$work"/*/data/"$service")
[ -n "$(ls -A "$src")" ] || die "this backup has no data for $service"

echo "This replaces the current $service data with the copy in $(basename "$archive")."
read -r -p "Type yes to continue: " answer
[ "$answer" = yes ] || die "stopped, nothing was changed"

cd "$REPO"
dest=$(data_dir "$service")
if [ -z "$dest" ]; then            # a freshly rebuilt server
  [ "$service" != barstock ] || mkdir -p "$REPO/barstock-data"
  docker compose up --no-start "$service"
  dest=$(data_dir "$service")
  [ -n "$dest" ] || die "could not find where $service keeps its data"
fi
docker compose stop "$service"

# Keep what was there, in case the restore was a mistake.
mkdir -p "$STATE"
undo="$STATE/before-restore-$service-$(date +%Y-%m-%d_%H%M%S).tar.gz"
(umask 077; tar -C "$dest" --numeric-owner --exclude=./cache -czf "$undo" .)

rsync -a --numeric-ids --delete --exclude /cache/ "$src/" "$dest/"
docker compose up -d "$service"
echo "Done. $service is running on the restored data."
echo "The data it replaced is saved in $undo"
