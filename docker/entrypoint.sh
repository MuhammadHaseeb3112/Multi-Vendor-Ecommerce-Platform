#!/bin/sh
set -e

python manage.py migrate --noinput
python manage.py createcachetable
python manage.py collectstatic --noinput
# WebP thumbnails for any product image that has none yet (fast when up to date).
python manage.py generate_thumbnails

# Public demo: load the demo data set on first start (no-op when data exists).
case "${DEMO_MODE:-False}" in
  1|true|True|yes) python manage.py seed_demo ;;
esac

exec "$@"
