"""Logging, request IDs and error tracking.

- Every log line carries the ID of the request it belongs to. The ID comes
  from the client's X-Request-ID header when it looks safe, otherwise a new
  one is made, and it is sent back in the response's X-Request-ID header.
- LOG_FORMAT=json writes one JSON object per line, for a log service to
  index. Unset means: JSON in production, plain text in development.
- Unhandled errors are logged with their traceback and answered with a 500
  that names the request ID, so a bug report can be matched to the log.
- With SENTRY_DSN set, unhandled errors are also sent to Sentry. Request bodies,
  user details and local variables are never sent, so sign-in codes and
  tokens stay out of it.
"""

import json
import logging
import re
import sys
import time
import uuid
from contextvars import ContextVar
from datetime import UTC, datetime

import sentry_sdk
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.config import Settings

REQUEST_ID_HEADER = "X-Request-ID"
# Accept a caller's ID only if it can't smuggle anything odd into the logs
_SAFE_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)

logger = logging.getLogger("cracken.request")

# Attributes every LogRecord has; anything else came from `extra=`
_STANDARD_ATTRS = set(logging.LogRecord("", 0, "", 0, "", None, None).__dict__) | {
    "message",
    "asctime",
    "request_id",
    "taskName",
    "color_message",  # uvicorn's copy of the message with terminal colours
}


class RequestIdFilter(logging.Filter):
    """Stamp each record with the current request's ID (or None)."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_var.get()
        return True


class JsonFormatter(logging.Formatter):
    """One JSON object per line: time, level, logger, message, request ID, extras."""

    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(
                timespec="milliseconds"
            ),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": getattr(record, "request_id", None),
        }
        for key, value in record.__dict__.items():
            if key not in _STANDARD_ATTRS and not key.startswith("_"):
                entry[key] = value
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, default=str)


TEXT_FORMAT = "%(asctime)s %(levelname)s %(name)s [%(request_id)s] %(message)s"


def configure_logging(config: Settings) -> None:
    """Send all logs (the app's and uvicorn's) to stdout in the chosen format."""
    handler = logging.StreamHandler(sys.stdout)
    handler.addFilter(RequestIdFilter())
    if config.log_format == "json":
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(logging.Formatter(TEXT_FORMAT))
    handler._cracken = True  # so a second call replaces it instead of adding one

    root = logging.getLogger()
    for old in [h for h in root.handlers if getattr(h, "_cracken", False)]:
        root.removeHandler(old)
    root.addHandler(handler)
    root.setLevel(config.LOG_LEVEL)

    # Uvicorn's own loggers go through ours, so they're JSON too. Its access
    # log is off: RequestContextMiddleware logs each request with its ID.
    for name in ("uvicorn", "uvicorn.error"):
        uv = logging.getLogger(name)
        uv.handlers.clear()
        uv.propagate = True
    logging.getLogger("uvicorn.access").disabled = True


def init_error_tracking(config: Settings) -> bool:
    """Start Sentry if SENTRY_DSN is set. Returns whether it was started."""
    if not config.SENTRY_DSN:
        return False
    sentry_sdk.init(
        dsn=config.SENTRY_DSN,
        environment=config.ENVIRONMENT,
        release=config.SENTRY_RELEASE,
        traces_sample_rate=config.SENTRY_TRACES_SAMPLE_RATE,
        # Keep personal data and secrets out: no request bodies (sign-in
        # codes, Apple tokens), no user details, no local variables
        data_collection={
            "user_info": False,
            "http_bodies": [],
            "stack_frame_variables": False,
        },
    )
    return True


class RequestContextMiddleware:
    """Give each request an ID, log it once done, and turn crashes into a 500.

    Plain ASGI rather than BaseHTTPMiddleware, so the request ID stays set
    for everything that runs while handling the request.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        incoming = _header(scope, REQUEST_ID_HEADER)
        request_id = (
            incoming
            if incoming and _SAFE_REQUEST_ID.match(incoming)
            else uuid.uuid4().hex
        )
        token = request_id_var.set(request_id)
        start = time.perf_counter()
        status_code = 500
        response_started = False

        async def send_with_id(message: Message) -> None:
            nonlocal status_code, response_started
            if message["type"] == "http.response.start":
                response_started = True
                status_code = message["status"]
                headers = list(message.get("headers", []))
                headers.append(
                    (REQUEST_ID_HEADER.lower().encode(), request_id.encode())
                )
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        except Exception as exc:
            # Does nothing unless init_error_tracking started Sentry
            sentry_sdk.capture_exception(exc)
            logger.exception("Unhandled error on %s %s", scope["method"], scope["path"])
            if response_started:
                raise
            body = json.dumps(
                {"detail": "Internal server error", "request_id": request_id}
            ).encode()
            await send_with_id(
                {
                    "type": "http.response.start",
                    "status": 500,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"content-length", str(len(body)).encode()),
                    ],
                }
            )
            await send_with_id({"type": "http.response.body", "body": body})
        finally:
            duration_ms = round((time.perf_counter() - start) * 1000, 1)
            # Health checks run every few seconds: keep them out of INFO logs
            level = logging.DEBUG if scope["path"] == "/health" else logging.INFO
            # The path only: a query string could hold something secret
            logger.log(
                level,
                "%s %s %s",
                scope["method"],
                scope["path"],
                status_code,
                extra={
                    "method": scope["method"],
                    "path": scope["path"],
                    "status": status_code,
                    "duration_ms": duration_ms,
                },
            )
            request_id_var.reset(token)


def _header(scope: Scope, name: str) -> str | None:
    wanted = name.lower().encode()
    for key, value in scope.get("headers", []):
        if key == wanted:
            return value.decode("latin-1")
    return None
