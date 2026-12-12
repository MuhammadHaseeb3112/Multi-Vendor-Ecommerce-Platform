# Deploying MarketHub (public demo)

For a Linux server with Docker that already runs a Caddy reverse proxy on
ports 80/443 and a shared Docker network called `edge`. MarketHub publishes no
ports of its own; Caddy reaches it as `markethub-web:8000`.

Needs about 0.5 GB RAM and 1.5 GB disk. Works on x86-64 and ARM64.

## 1. Domain

Point a (sub)domain at the server, e.g. a DuckDNS name such as
`mh-markethub.duckdns.org`.

## 2. Get the code and configure

```bash
git clone https://github.com/MuhammadHaseeb3112/Multi-Vendor-Ecommerce-Platform.git markethub
cd markethub
cp deploy/env.prod.example deploy/.env.prod
nano deploy/.env.prod        # SECRET_KEY, POSTGRES_PASSWORD, your domain
```

## 3. Start

```bash
df -h /                       # check there is at least 5 GB free first
docker network create edge 2>/dev/null || true
docker compose -p markethub -f deploy/compose.prod.yml --env-file deploy/.env.prod up -d --build
docker compose -p markethub -f deploy/compose.prod.yml --env-file deploy/.env.prod ps
```

On first start the container runs migrations and, because `DEMO_MODE=True`,
loads the demo data set (demo logins, 5 stores, 26 products, 30 orders).

## 4. Add the site to Caddy

In the Caddyfile of the stack that owns ports 80/443:

```
markethub.example.com {
	encode zstd gzip
	header {
		Strict-Transport-Security "max-age=31536000; includeSubDomains"
		-Server
	}
	reverse_proxy markethub-web:8000
}
```

Reload that Caddy. It gets the HTTPS certificate by itself.

## 5. Nightly reset (keeps the demo clean)

```bash
crontab -e
# 03:30 every night
30 3 * * * cd ~/markethub && docker compose -p markethub -f deploy/compose.prod.yml --env-file deploy/.env.prod exec -T markethub-web python manage.py seed_demo --reset >> ~/markethub-reset.log 2>&1
```

## 6. Backups (database + uploads, off the server)

`deploy/backup.sh` runs `pg_dump` (custom format, compressed) and archives the
uploaded media, checks that the dump can be read, keeps **7 daily and 4
weekly** (Sunday) backups in `~/backups/markethub/`, and copies them to an
S3-compatible bucket with the same retention. Fill in the `BACKUP_S3_*`
settings in `deploy/.env.prod` (see `env.prod.example`; Oracle Object Storage
works through its S3-compatible endpoint). Without a bucket the script still
backs up locally and prints a warning.

```bash
crontab -e
# daily at 22:15 UTC (03:15 in Pakistan), before the demo reset
15 22 * * * bash ~/markethub/deploy/backup.sh >> ~/markethub-backup.log 2>&1
# every Monday: prove the newest backup restores (scratch database, live data untouched)
45 22 * * 1 bash ~/markethub/deploy/restore.sh --verify latest >> ~/markethub-backup.log 2>&1
```

The upload uses the `aws` CLI if it is installed, otherwise the official
`amazon/aws-cli` Docker image (pulled on first use).

### Restore

```bash
cd ~/markethub
bash deploy/restore.sh --list                 # what is available (server + bucket)
bash deploy/restore.sh --verify latest        # test only: scratch database, then dropped
bash deploy/restore.sh latest                 # real restore (asks you to type "restore")
bash deploy/restore.sh markethub-db-20261212-2215.dump   # a specific backup
```

A real restore checks the backup in a scratch database first, saves the
current database to `~/backups/markethub/pre-restore/`, stops the web
container, restores the database and the media archive, starts the web
container and waits for `/health/`. On a brand-new server it downloads the
backup from the bucket.

## 7. Monitoring

- **Health:** `GET /health/` returns `{"status": "ok", "database": "ok", "cache": "ok"}`
  (HTTP 503 if PostgreSQL or Redis does not answer). The container health check,
  the deploy script and the uptime check use it.
- **Uptime:** `.github/workflows/uptime.yml` calls `/health/` every 15 minutes;
  a failed run sends GitHub's failure email. For SMS/phone alerts, also add
  the URL to a free monitor such as UptimeRobot or Better Stack.
- **Logs:** one JSON line per event with a `request_id`, also sent back as the
  `X-Request-ID` response header. Find everything about one request:
  `docker compose -p markethub -f deploy/compose.prod.yml --env-file deploy/.env.prod logs markethub-web | grep <request_id>`
- **Errors:** set `SENTRY_DSN` to send server and browser errors to Sentry
  (no personal data is sent). The release is the deployed git commit.

## 8. Caddy (static files, media, compression)

Static files are served by WhiteNoise with content-hashed names
(`Cache-Control: max-age=31536000, immutable`, pre-compressed gzip/Brotli).
Product thumbnails under `/media/thumbs/` are named after their content and
cached for a year (`immutable`); other uploads for a week. Let Caddy compress
the HTML too (zstd or gzip, whichever the browser supports) in the MarketHub
site block of the shared Caddyfile:

```
mh-markethub.duckdns.org {
	encode zstd gzip
	reverse_proxy markethub-web:8000
	header {
		Strict-Transport-Security "max-age=31536000; includeSubDomains"
	}
}
```

The Caddyfile is built into the Caddy image (MHTalk's `deploy/Dockerfile.frontend`),
so after changing it rebuild Caddy:
`docker compose -p mhtalk -f docker-compose.prod.yml --env-file .env.prod build caddy`
and then `... up -d --no-deps caddy` (always with `--env-file`).

## Updating

By hand, with a health check and automatic rollback:

```bash
cd ~/markethub && bash deploy/deploy.sh
```

## Automatic deploys (GitHub Actions)

Every push runs the tests on PostgreSQL (`.github/workflows/ci.yml`). When
they pass on `main`, `.github/workflows/deploy.yml` connects to the server over
SSH and runs `deploy/deploy.sh`: it pulls the new code, rebuilds, waits for the
container health check and for the site through Caddy, and goes back to the
previous version if either fails.

Turn it on once, in the GitHub repository under
**Settings → Secrets and variables → Actions**:

| Kind | Name | Value |
|---|---|---|
| Secret | `DEPLOY_HOST` | the server's public IP |
| Secret | `DEPLOY_USER` | `ubuntu` |
| Secret | `DEPLOY_SSH_KEY` | a private key whose public key is in the server's `~/.ssh/authorized_keys` |
| Variable | `DEPLOY_ENABLED` | `true` |
| Variable | `DEPLOY_URL` | `https://mh-markethub.duckdns.org` |

A deploy can also be started by hand from the **Actions** tab (Deploy → Run workflow).

## What demo mode does

- The login page offers one-click roles. "Customer" and "Vendor" create a
  private visitor account; a vendor gets their own copy of a store to manage.
  Visitors never see each other's data.
- The shared Admin login is read-only: every page opens, nothing submitted is
  saved, so all visitors see the same clean marketplace.
- Reviews, product questions, sign-ups, password and profile changes are off.
- No email is sent.
- Django's built-in admin is off unless `ADMIN_URL` is set in `.env` (e.g.
  `ADMIN_URL=my-secret-admin-path`). Then it is served at that path, and only
  your own superuser can use it: the demo accounts (`demo_*`, `visitor_*`) are
  refused and failed logins are throttled. The app's own admin panel stays at
  `/admin-panel/`.
