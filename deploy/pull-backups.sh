#!/bin/sh
# Copy the server's backups to this machine (the backups are not safe while they exist only on
# the server). Run it daily, for example from cron or a macOS launch agent.
#
#   CAIRN_HOST=ubuntu@203.0.113.7 deploy/pull-backups.sh
#
# It never deletes here: when the server removes an old backup, the copy here stays. The backups
# hold password hashes and encrypted tokens, so the folder is private (mode 700). The SSH user
# needs sudo, because the backup folder on the server belongs to uid 10001.
set -eu

HOST=${CAIRN_HOST:?Set CAIRN_HOST, for example ubuntu@203.0.113.7}
DIR=${CAIRN_DIR:-/srv/cairn}
DEST=${CAIRN_BACKUP_DEST:-$HOME/Backups/cairn}

mkdir -p "$DEST"
chmod 700 "$DEST"
rsync -rt --exclude '.*.partial*' --rsync-path="sudo rsync" "$HOST:$DIR/backups/" "$DEST/"
echo "$(date '+%Y-%m-%d %H:%M') pulled backups from $HOST into $DEST: $(ls "$DEST" | wc -l | tr -d ' ') backups here"
