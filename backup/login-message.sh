#!/bin/sh
# Installed as /etc/update-motd.d/99-shack-backup. Shows the backup status at every login,
# so a drive that was unplugged or died gets noticed.
last=$(cat /var/lib/shack-backup/last-success 2>/dev/null || echo 0)
hours=$(( ($(date +%s) - last) / 3600 ))
if [ "$last" -eq 0 ]; then
  echo "*** BACKUPS: none has finished yet. Check: journalctl -u shack-backup -n 30 ***"
elif [ "$hours" -ge 48 ]; then
  echo "*** BACKUPS: last good one was $((hours / 24)) days ago. Check: journalctl -u shack-backup -n 30 ***"
else
  echo "Backups: last good one $hours hours ago."
fi
