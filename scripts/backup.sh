#!/usr/bin/env sh
# Backs up the Nexus and n8n databases plus uploaded files.
#   ./scripts/backup.sh [output-dir]       (default: ./backups)
# Schedule it with cron/systemd on the Docker host, e.g. daily at 02:00:
#   0 2 * * * cd /opt/nexus-ai && ./scripts/backup.sh >> backups/backup.log 2>&1
set -eu
# Prevent Git Bash (Windows) from rewriting container paths such as /data.
export MSYS_NO_PATHCONV=1

OUT_DIR="${1:-./backups}"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
KEEP_DAYS="${KEEP_DAYS:-14}"
mkdir -p "$OUT_DIR"

# shellcheck disable=SC1091
set -a; . ./.env; set +a

echo "[$STAMP] dumping $POSTGRES_DB"
docker compose exec -T postgres pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --format=custom --no-owner > "$OUT_DIR/nexus-$STAMP.dump"

echo "[$STAMP] dumping $N8N_DB_NAME"
docker compose exec -T postgres pg_dump -U "$POSTGRES_USER" -d "$N8N_DB_NAME" --format=custom --no-owner > "$OUT_DIR/n8n-$STAMP.dump"

echo "[$STAMP] archiving uploads"
docker compose exec -T backend tar -C /data -czf - uploads > "$OUT_DIR/uploads-$STAMP.tar.gz"

find "$OUT_DIR" -type f \( -name '*.dump' -o -name 'uploads-*.tar.gz' \) -mtime +"$KEEP_DAYS" -delete
echo "[$STAMP] backup complete -> $OUT_DIR"
