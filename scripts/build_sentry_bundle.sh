#!/usr/bin/env bash
# Rebuild static/vendor/sentry/sentry-browser.min.js (the browser error
# reporter, served from our own domain so the CSP needs no CDN).
#   bash scripts/build_sentry_bundle.sh 11.27.0
set -euo pipefail
VERSION="${1:-11.27.0}"
OUT="$(cd "$(dirname "$0")/.." && pwd)/static/vendor/sentry"
WORK="$(mktemp -d)"
cd "$WORK"
npm init -y >/dev/null
npm install --silent "@sentry/browser@$VERSION" esbuild
printf 'import { init, captureException } from "@sentry/browser";\nwindow.Sentry = { init, captureException };\n' > entry.js
npx esbuild entry.js --bundle --minify --format=iife --target=es2018 --outfile="$OUT/sentry-browser.min.js"
cp node_modules/@sentry/browser/LICENSE "$OUT/LICENSE"
echo "Built @sentry/browser $VERSION -> $OUT/sentry-browser.min.js"
