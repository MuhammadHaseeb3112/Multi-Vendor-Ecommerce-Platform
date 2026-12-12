"""Request IDs, structured JSON logs and error reporting.

Every request gets an ID: the X-Request-ID header from the proxy when it is a
sane value, otherwise a new one. It is sent back in the X-Request-ID response
header, added to every log line written while the request runs, and tagged on
Sentry events, so one ID links a user's report, the logs and the error.
"""
import json
import logging
import re
import time
import uuid
from contextvars import ContextVar

request_id_var = ContextVar("markethub_request_id", default="-")
_VALID_ID = re.compile(r"^[A-Za-z0-9._-]{8,128}$")
access_log = logging.getLogger("markethub.access")


class RequestIDFilter(logging.Filter):
    """Put the current request ID on every log record."""

    def filter(self, record):
        record.request_id = request_id_var.get()
        return True


class JSONFormatter(logging.Formatter):
    """One JSON object per line: easy to search with jq, Loki, CloudWatch..."""

    RESERVED = set(vars(logging.makeLogRecord({}))) | {"message", "asctime", "request_id"}

    def format(self, record):
        entry = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S") + f".{int(record.msecs):03d}Z",
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": getattr(record, "request_id", "-"),
        }
        # Extra fields passed with logger.info(..., extra={...})
        for key, value in record.__dict__.items():
            if key not in self.RESERVED and not key.startswith("_"):
                entry[key] = value
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, default=str)


JSONFormatter.converter = time.gmtime


class RequestIDMiddleware:
    """First middleware: assign the request ID and write one access-log line."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        incoming = request.headers.get("X-Request-ID", "")
        request_id = incoming if _VALID_ID.match(incoming) else uuid.uuid4().hex
        request.request_id = request_id
        token = request_id_var.set(request_id)
        _tag_sentry(request_id)
        started = time.monotonic()
        try:
            response = self.get_response(request)
            response["X-Request-ID"] = request_id
            user = getattr(request, "user", None)
            access_log.info(
                "%s %s %s", request.method, request.path, response.status_code,
                extra={
                    "method": request.method,
                    "path": request.path,
                    "status": response.status_code,
                    "duration_ms": round((time.monotonic() - started) * 1000, 1),
                    "user_id": user.pk if user is not None and user.is_authenticated else None,
                },
            )
            return response
        finally:
            request_id_var.reset(token)


def _tag_sentry(request_id):
    try:
        import sentry_sdk
    except ImportError:  # pragma: no cover - sentry-sdk is in requirements
        return
    sentry_sdk.get_isolation_scope().set_tag("request_id", request_id)


def init_sentry(dsn, environment, release, traces_sample_rate):
    """Backend error reporting. Called from settings only when SENTRY_DSN is set."""
    import sentry_sdk
    from sentry_sdk.integrations.django import DjangoIntegration

    sentry_sdk.init(
        dsn=dsn,
        environment=environment,
        release=release or None,
        integrations=[DjangoIntegration()],
        traces_sample_rate=traces_sample_rate,
        send_default_pii=False,  # no emails, IPs or cookies in error reports
    )
