# shellcheck shell=bash disable=SC2034
# Settings and helpers shared by the backup scripts. Not meant to be run by itself.

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"   # the homelab folder
MOUNT=/mnt/shack-backup                                   # where the USB drive appears
LABEL=shack-backup                                        # the USB drive's name
STATE=/var/lib/shack-backup                               # notes on the last run
KEEP_DAILY=14
KEEP_MONTHLY=6

die() { echo "ERROR: $*" >&2; exit 1; }

need_root() { [ "$(id -u)" -eq 0 ] || die "run this with sudo"; }

# Without this check, an unplugged USB drive would mean backups quietly landing on the
# laptop's own disk.
need_usb() {
  mountpoint -q "$MOUNT" || mount "$MOUNT" 2>/dev/null || true
  mountpoint -q "$MOUNT" || die "the backup USB drive is not mounted at $MOUNT. Is it plugged in?"
}

# The folder on disk that holds a service's live data. Prints nothing if there isn't one.
data_dir() {
  local name
  case "$1" in
    barstock) [ ! -d "$REPO/barstock-data" ] || echo "$REPO/barstock-data" ;;
    gymjournal|zombie-scores|open-webui)
      local volume=$1
      [ "$1" = open-webui ] || volume=$1-data
      name=$(docker volume ls -q \
        --filter "label=com.docker.compose.project=$(basename "$REPO")" \
        --filter "label=com.docker.compose.volume=$volume")
      [ -z "$name" ] || docker volume inspect -f '{{.Mountpoint}}' "$name" ;;
    *) die "unknown service: $1" ;;
  esac
}
