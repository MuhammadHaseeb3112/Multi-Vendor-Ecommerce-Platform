"""Gunicorn settings (used by deploy/compose.prod.yml and the Dockerfile).

Every value can be overridden with an environment variable."""
import multiprocessing
import os

bind = os.getenv("GUNICORN_BIND", "0.0.0.0:8000")
# The usual rule for sync workers: 2 x CPU cores + 1.
workers = int(os.getenv("WEB_CONCURRENCY", multiprocessing.cpu_count() * 2 + 1))
# Sync workers (1 thread). Measured with k6: on a 2-core machine 2 threads
# per worker were slower (CPU-bound Python + GIL). Try GUNICORN_THREADS=2 on
# a bigger server if the database is the slow part.
threads = int(os.getenv("GUNICORN_THREADS", "1"))
# Seconds a request may take before the worker is restarted.
timeout = int(os.getenv("GUNICORN_TIMEOUT", "60"))
graceful_timeout = int(os.getenv("GUNICORN_GRACEFUL_TIMEOUT", "30"))
# Keep the connection from Caddy open between requests.
keepalive = int(os.getenv("GUNICORN_KEEPALIVE", "5"))
# Recycle workers now and then so slow memory growth can't build up.
max_requests = int(os.getenv("GUNICORN_MAX_REQUESTS", "1000"))
max_requests_jitter = int(os.getenv("GUNICORN_MAX_REQUESTS_JITTER", "100"))
# Load the app once, then fork: less memory per worker, faster restarts.
preload_app = os.getenv("GUNICORN_PRELOAD", "True") == "True"
# Heartbeat files in RAM, not on the container's disk.
worker_tmp_dir = "/dev/shm"
# The app writes its own JSON access line with the request ID
# (api/observability.py); Gunicorn only logs errors.
accesslog = None
errorlog = "-"
loglevel = os.getenv("GUNICORN_LOGLEVEL", "info")
forwarded_allow_ips = os.getenv("FORWARDED_ALLOW_IPS", "*")
