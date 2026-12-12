#!/usr/bin/env bash
# Restore (or test) a MarketHub backup made by deploy/backup.sh.
#
#   bash deploy/restore.sh --list                    # backups on the server and in the bucket
#   bash deploy/restore.sh --verify latest           # TEST: restore into a scratch database,
#                                                    #   check it, drop it (live site untouched)
#   bash deploy/restore.sh latest                    # REAL restore of the newest backup
#   bash deploy/restore.sh markethub-db-20261212-2215.dump   # a given backup
#
# A backup is looked for in ~/backups/markethub/{daily,weekly} first, then in
# the bucket (so a restore works on a brand-new server too).
#
# A real restore: stops the web container, takes a safety dump of the current
# database, restores the backup (and its media archive, if there is one),
# starts the web container again and waits for /health/. It asks for
# confirmation unless --yes is given.
set -euo pipefail

cd "$(dirname "$0")/.."
ENV_FILE="${ENV_FILE:-deploy/.env.prod}"
env_value() { [ -f "$ENV_FILE" ] && grep -E "^$1=" "$ENV_FILE" | tail -n1 | cut -d= -f2- | tr -d '"' || true; }
setting() { local v="${!1:-}"; [ -n "$v" ] && echo "$v" || env_value "$1"; }

BACKUP_DIR="${BACKUP_DIR:-$HOME/backups/markethub}"
DB_NAME="$(setting POSTGRES_DB)"; DB_NAME="${DB_NAME:-markethub}"
DB_USER="$(setting POSTGRES_USER)"; DB_USER="${DB_USER:-markethub}"
S3_BUCKET="$(setting BACKUP_S3_BUCKET)"
S3_PREFIX="$(setting BACKUP_S3_PREFIX)"; S3_PREFIX="${S3_PREFIX:-markethub}"
export AWS_ACCESS_KEY_ID="$(setting BACKUP_S3_ACCESS_KEY_ID)"
export AWS_SECRET_ACCESS_KEY="$(setting BACKUP_S3_SECRET_ACCESS_KEY)"
export AWS_DEFAULT_REGION="$(setting BACKUP_S3_REGION)"; AWS_DEFAULT_REGION="${AWS_DEFAULT_REGION:-us-east-1}"
S3_ENDPOINT="$(setting BACKUP_S3_ENDPOINT)"
SCRATCH_DB="markethub_restore_check"

log() { echo "[restore] $*"; }
die() { echo "[restore] ERROR: $*" >&2; exit 1; }

compose() { docker compose -p markethub -f deploy/compose.prod.yml --env-file "$ENV_FILE" "$@"; }
# psql/pg_restore against the server's database (BACKUP_LOCAL=1: local tools, for tests)
pg() {  # tool args...
  if [ "${BACKUP_LOCAL:-0}" = 1 ]; then "$@"; else compose exec -T db "$@" -U "$DB_USER"; fi
}
aws_cli() {
  local endpoint=(); [ -n "$S3_ENDPOINT" ] && endpoint=(--endpoint-url "$S3_ENDPOINT")
  if command -v aws >/dev/null 2>&1; then aws "${endpoint[@]}" "$@"
  else docker run --rm -e AWS_ACCESS_KEY_ID -e AWS_SECRET_ACCESS_KEY -e AWS_DEFAULT_REGION \
         -v "$BACKUP_DIR:$BACKUP_DIR" amazon/aws-cli "${endpoint[@]}" "$@"; fi
}

list_backups() {
  log "On this server:"
  ls -1t "$BACKUP_DIR"/daily/markethub-db-* "$BACKUP_DIR"/weekly/markethub-db-* 2>/dev/null | sed 's/^/  /' || true
  if [ -n "$S3_BUCKET" ]; then
    log "In s3://$S3_BUCKET/$S3_PREFIX:"
    for d in daily weekly; do aws_cli s3 ls "s3://$S3_BUCKET/$S3_PREFIX/$d/" | awk -v d="$d" '/markethub-db-/{print "  " d "/" $4}'; done
  fi
}

# Find a backup by name (or "latest"), downloading it from the bucket if needed.
fetch() {
  local want="$1" path=""
  if [ "$want" = latest ]; then
    path="$(ls -1 "$BACKUP_DIR"/daily/markethub-db-*.dump "$BACKUP_DIR"/weekly/markethub-db-*.dump 2>/dev/null \
            | awk -F/ '{print $NF "\t" $0}' | sort -r | head -n1 | cut -f2 || true)"
    if [ -z "$path" ] && [ -n "$S3_BUCKET" ]; then
      want="$(aws_cli s3 ls "s3://$S3_BUCKET/$S3_PREFIX/daily/" | awk '{print $4}' | grep '^markethub-db-' | sort -r | head -n1)"
      [ -n "$want" ] || die "no backups found"
    fi
  elif [ -f "$want" ]; then
    path="$want"
  else
    path="$(ls -1 "$BACKUP_DIR"/daily/"$want" "$BACKUP_DIR"/weekly/"$want" 2>/dev/null | head -n1 || true)"
  fi
  if [ -z "$path" ]; then
    [ -n "$S3_BUCKET" ] || die "backup $want not found and no bucket configured"
    mkdir -p "$BACKUP_DIR/restore"
    path="$BACKUP_DIR/restore/$want"
    aws_cli s3 cp --only-show-errors "s3://$S3_BUCKET/$S3_PREFIX/daily/$want" "$path" 2>/dev/null \
      || aws_cli s3 cp --only-show-errors "s3://$S3_BUCKET/$S3_PREFIX/weekly/$want" "$path" \
      || die "backup $want not found in the bucket"
    local media="${want/markethub-db-/markethub-media-}"; media="${media%.dump}.tar.gz"
    aws_cli s3 cp --only-show-errors "s3://$S3_BUCKET/$S3_PREFIX/daily/$media" "$BACKUP_DIR/restore/$media" 2>/dev/null \
      || aws_cli s3 cp --only-show-errors "s3://$S3_BUCKET/$S3_PREFIX/weekly/$media" "$BACKUP_DIR/restore/$media" 2>/dev/null || true
  fi
  echo "$path"
}

media_for() { local m="${1/markethub-db-/markethub-media-}"; echo "${m%.dump}.tar.gz"; }

verify() {  # dump-file: restore into a scratch DB, check it, drop it
  local file="$1"
  log "checking $(basename "$file") in a scratch database ($SCRATCH_DB)"
  pg dropdb --if-exists "$SCRATCH_DB" >/dev/null 2>&1 || true
  pg createdb "$SCRATCH_DB"
  if [ "${BACKUP_LOCAL:-0}" = 1 ]; then
    pg_restore --no-owner --exit-on-error -d "$SCRATCH_DB" "$file"
  else
    compose exec -T db pg_restore -U "$DB_USER" --no-owner --exit-on-error -d "$SCRATCH_DB" < "$file"
  fi
  local counts
  counts="$(pg psql -d "$SCRATCH_DB" -tAc "SELECT 'users=' || (SELECT count(*) FROM api_customuser) || ' products=' || (SELECT count(*) FROM api_product) || ' orders=' || (SELECT count(*) FROM api_order) || ' migrations=' || (SELECT count(*) FROM django_migrations)")"
  pg dropdb "$SCRATCH_DB" >/dev/null
  [[ "$counts" == *"migrations=0"* ]] && die "restored database has no migrations table rows"
  log "OK: $counts"
  local media; media="$(media_for "$file")"
  if [ -f "$media" ]; then tar -tzf "$media" >/dev/null && log "OK: media archive readable ($(tar -tzf "$media" | wc -l) entries)"; fi
}

restore() {  # dump-file
  local file="$1" yes="$2"
  verify "$file"
  if [ "$yes" != 1 ]; then
    read -r -p "Replace the LIVE database '$DB_NAME' with $(basename "$file")? Type 'restore': " answer
    [ "$answer" = restore ] || die "cancelled"
  fi
  mkdir -p "$BACKUP_DIR/pre-restore"
  local safety="$BACKUP_DIR/pre-restore/markethub-db-before-restore-$(date -u +%Y%m%d-%H%M%S).dump"
  if [ "${BACKUP_LOCAL:-0}" = 1 ]; then pg_dump -Fc --no-owner -d "$DB_NAME" > "$safety"
  else compose exec -T db pg_dump -U "$DB_USER" -d "$DB_NAME" -Fc --no-owner > "$safety"; fi
  log "safety copy of the current database: $safety"

  [ "${BACKUP_LOCAL:-0}" = 1 ] || compose stop markethub-web
  if [ "${BACKUP_LOCAL:-0}" = 1 ]; then
    pg_restore --no-owner --clean --if-exists --single-transaction -d "$DB_NAME" "$file"
  else
    compose exec -T db pg_restore -U "$DB_USER" --no-owner --clean --if-exists --single-transaction -d "$DB_NAME" < "$file"
  fi
  local media; media="$(media_for "$file")"
  if [ -f "$media" ]; then
    if [ "${BACKUP_LOCAL:-0}" = 1 ]; then tar -xzf "$media" -C .
    else compose run --rm --no-deps -T --entrypoint "" markethub-web tar -xzf - -C /app < "$media"; fi
    log "media restored"
  fi
  if [ "${BACKUP_LOCAL:-0}" != 1 ]; then
    compose start markethub-web
    for _ in $(seq 1 30); do
      if compose exec -T markethub-web python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://localhost:8000/health/', timeout=5).status == 200 else 1)" 2>/dev/null; then
        log "restore finished; /health/ is OK"; return 0
      fi
      sleep 4
    done
    die "web container is not healthy after the restore (safety copy: $safety)"
  fi
  log "restore finished"
}

case "${1:-}" in
  --list) list_backups ;;
  --verify) verify "$(fetch "${2:-latest}")" ;;
  ""|-h|--help) sed -n '2,18p' "$0" ;;
  *) yes=0; [ "${2:-}" = --yes ] && yes=1; restore "$(fetch "$1")" "$yes" ;;
esac
