#!/usr/bin/env sh
# Restores a backup created by scripts/backup.sh.
#   ./scripts/restore.sh backups 20261130T020000Z
# Stops the application services, restores both databases and uploads, then restarts.
set -eu
# Prevent Git Bash (Windows) from rewriting container paths such as /data.
export MSYS_NO_PATHCONV=1

DIR="$1"
STAMP="$2"
# shellcheck disable=SC1091
set -a; . ./.env; set +a

for f in "$DIR/nexus-$STAMP.dump" "$DIR/n8n-$STAMP.dump" "$DIR/uploads-$STAMP.tar.gz"; do
  [ -f "$f" ] || { echo "missing $f" >&2; exit 1; }
done

echo "This will OVERWRITE the current databases and uploads. Type 'restore' to continue:"
read -r answer
[ "$answer" = "restore" ] || { echo "aborted"; exit 1; }

docker compose stop backend worker beat n8n frontend
docker compose exec -T postgres pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --no-owner < "$DIR/nexus-$STAMP.dump"
docker compose exec -T postgres pg_restore -U "$POSTGRES_USER" -d "$N8N_DB_NAME" --clean --if-exists --no-owner < "$DIR/n8n-$STAMP.dump"
docker compose run --rm --no-deps --entrypoint sh backend -c "rm -rf /data/uploads/* && tar -C /data -xzf -" < "$DIR/uploads-$STAMP.tar.gz"
docker compose up -d
echo "restore complete"
