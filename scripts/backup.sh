#!/usr/bin/env bash
# Daily backup of the database and avatars. Cron: 15 2 * * * /opt/anshapi/scripts/backup.sh
set -euo pipefail
cd "$(dirname "$0")/.."
dir="${BACKUP_DIR:-/var/backups/anshapi}"
stamp="$(date +%Y%m%d-%H%M%S)"
umask 077
mkdir -p "$dir"
docker compose exec -T db pg_dump -U anshapi -Fc anshapi > "$dir/db-$stamp.dump.tmp"
docker compose exec -T db pg_restore --list < "$dir/db-$stamp.dump.tmp" > /dev/null   # fail if unreadable
mv "$dir/db-$stamp.dump.tmp" "$dir/db-$stamp.dump"
docker compose exec -T app tar -C /data -cz avatars > "$dir/avatars-$stamp.tar.gz"
find "$dir" -type f -mtime +"${KEEP_DAYS:-14}" -delete
echo "Backup written to $dir ($stamp)"
