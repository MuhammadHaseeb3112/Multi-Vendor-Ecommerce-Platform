#!/usr/bin/env bash
# MarketHub backups: database (pg_dump custom format, compressed) + uploaded
# media, kept on the server AND copied to S3-compatible object storage
# (Oracle Object Storage, AWS S3, Backblaze B2, Cloudflare R2, MinIO...).
#
#   bash ~/markethub/deploy/backup.sh          # run from cron, daily
#
# Retention (both on the server and in the bucket):
#   daily/   the last 7 days
#   weekly/  the last 4 Sundays (a Sunday's backup is also stored as weekly)
#
# Settings come from deploy/.env.prod (see deploy/env.prod.example):
#   BACKUP_S3_BUCKET, BACKUP_S3_ENDPOINT, BACKUP_S3_REGION,
#   BACKUP_S3_ACCESS_KEY_ID, BACKUP_S3_SECRET_ACCESS_KEY, BACKUP_S3_PREFIX
# Without BACKUP_S3_BUCKET the backup stays on the server only (and says so).
#
# Restore: deploy/restore.sh (it can also test a backup without touching the
# live database: bash deploy/restore.sh --verify latest).
set -euo pipefail

cd "$(dirname "$0")/.."
ENV_FILE="${ENV_FILE:-deploy/.env.prod}"
env_value() { [ -f "$ENV_FILE" ] && grep -E "^$1=" "$ENV_FILE" | tail -n1 | cut -d= -f2- | tr -d '"' || true; }
setting() { local v="${!1:-}"; [ -n "$v" ] && echo "$v" || env_value "$1"; }

BACKUP_DIR="${BACKUP_DIR:-$HOME/backups/markethub}"
KEEP_DAILY="${KEEP_DAILY:-7}"
KEEP_WEEKLY="${KEEP_WEEKLY:-4}"
DB_NAME="$(setting POSTGRES_DB)"; DB_NAME="${DB_NAME:-markethub}"
DB_USER="$(setting POSTGRES_USER)"; DB_USER="${DB_USER:-markethub}"
S3_BUCKET="$(setting BACKUP_S3_BUCKET)"
S3_PREFIX="$(setting BACKUP_S3_PREFIX)"; S3_PREFIX="${S3_PREFIX:-markethub}"
export AWS_ACCESS_KEY_ID="$(setting BACKUP_S3_ACCESS_KEY_ID)"
export AWS_SECRET_ACCESS_KEY="$(setting BACKUP_S3_SECRET_ACCESS_KEY)"
export AWS_DEFAULT_REGION="$(setting BACKUP_S3_REGION)"; AWS_DEFAULT_REGION="${AWS_DEFAULT_REGION:-us-east-1}"
S3_ENDPOINT="$(setting BACKUP_S3_ENDPOINT)"

log() { echo "[backup $(date -u +%Y-%m-%dT%H:%M:%SZ)] $*"; }

# How to reach the database and the media volume. Production: through the
# Docker Compose stack. BACKUP_LOCAL=1 (tests): local pg_dump and ./media.
compose() { docker compose -p markethub -f deploy/compose.prod.yml --env-file "$ENV_FILE" "$@"; }
dump_db() {
  if [ "${BACKUP_LOCAL:-0}" = 1 ]; then
    pg_dump -Fc -Z 6 --no-owner -d "$DB_NAME"
  else
    compose exec -T db pg_dump -U "$DB_USER" -d "$DB_NAME" -Fc -Z 6 --no-owner
  fi
}
dump_media() {
  if [ "${BACKUP_LOCAL:-0}" = 1 ]; then
    tar -czf - -C . media
  else
    compose exec -T markethub-web tar -czf - -C /app media
  fi
}
aws_cli() {
  local endpoint=(); [ -n "$S3_ENDPOINT" ] && endpoint=(--endpoint-url "$S3_ENDPOINT")
  if command -v aws >/dev/null 2>&1; then
    aws "${endpoint[@]}" "$@"
  else
    docker run --rm -e AWS_ACCESS_KEY_ID -e AWS_SECRET_ACCESS_KEY -e AWS_DEFAULT_REGION \
      -v "$BACKUP_DIR:$BACKUP_DIR" amazon/aws-cli "${endpoint[@]}" "$@"
  fi
}

mkdir -p "$BACKUP_DIR/daily" "$BACKUP_DIR/weekly"
chmod 700 "$BACKUP_DIR"
STAMP="${BACKUP_STAMP:-$(date -u +%Y%m%d-%H%M)}"  # BACKUP_STAMP: tests only
DB_FILE="$BACKUP_DIR/daily/markethub-db-$STAMP.dump"
MEDIA_FILE="$BACKUP_DIR/daily/markethub-media-$STAMP.tar.gz"

# 1. Dump to temporary files first, so a failed dump never looks like a backup.
dump_db > "$DB_FILE.part"
mv "$DB_FILE.part" "$DB_FILE"
dump_media > "$MEDIA_FILE.part"
mv "$MEDIA_FILE.part" "$MEDIA_FILE"
chmod 600 "$DB_FILE" "$MEDIA_FILE"

# 2. A dump that pg_restore cannot read is not a backup: check it now.
if [ "${BACKUP_LOCAL:-0}" = 1 ]; then
  pg_restore --list "$DB_FILE" > /dev/null
else
  compose exec -T db pg_restore --list < "$DB_FILE" > /dev/null
fi
log "db $(du -h "$DB_FILE" | cut -f1), media $(du -h "$MEDIA_FILE" | cut -f1)"

# 3. Sunday: keep this one as a weekly backup too.
if [ "$(date -u +%u)" = 7 ] || [ "${FORCE_WEEKLY:-0}" = 1 ]; then
  cp "$DB_FILE" "$MEDIA_FILE" "$BACKUP_DIR/weekly/"
fi

# 4. Local retention: newest KEEP_DAILY / KEEP_WEEKLY sets.
prune_local() {  # dir keep
  for kind in db media; do
    ls -1t "$1"/markethub-"$kind"-* 2>/dev/null | tail -n +"$(( $2 + 1 ))" | xargs -r rm -f --
  done
}
prune_local "$BACKUP_DIR/daily" "$KEEP_DAILY"
prune_local "$BACKUP_DIR/weekly" "$KEEP_WEEKLY"

# 5. Off the server.
if [ -z "$S3_BUCKET" ]; then
  log "WARNING: BACKUP_S3_BUCKET is not set - this backup exists on this server only"
  exit 0
fi
REMOTE="s3://$S3_BUCKET/$S3_PREFIX"
aws_cli s3 cp --only-show-errors "$DB_FILE" "$REMOTE/daily/"
aws_cli s3 cp --only-show-errors "$MEDIA_FILE" "$REMOTE/daily/"
if [ -f "$BACKUP_DIR/weekly/$(basename "$DB_FILE")" ]; then
  aws_cli s3 cp --only-show-errors "$DB_FILE" "$REMOTE/weekly/"
  aws_cli s3 cp --only-show-errors "$MEDIA_FILE" "$REMOTE/weekly/"
fi

# Remote retention: the same policy, by name (names sort by date).
prune_remote() {  # folder keep
  for kind in db media; do
    aws_cli s3 ls "$REMOTE/$1/" | awk '{print $4}' | grep "^markethub-$kind-" | sort -r \
      | tail -n +"$(( $2 + 1 ))" | while read -r name; do
        aws_cli s3 rm --only-show-errors "$REMOTE/$1/$name"
      done
  done
}
prune_remote daily "$KEEP_DAILY"
prune_remote weekly "$KEEP_WEEKLY"
log "uploaded to $REMOTE"
