"""Structured events with request-local correlation and bounded stdout delivery."""

import atexit
import json
import logging
import os
import re
import sys
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path
from queue import Empty, Full, Queue
from threading import Event, Thread
from time import monotonic
from uuid import uuid4

from utils import get_env_var


correlation_id: ContextVar[str | None] = ContextVar("correlation_id", default=None)
ASGI_ERROR_LOGGED = "_template_error_logged"
_LOGGER_PREFIX = "template."
_EVENT_NAME = re.compile(r"[a-z][a-z0-9_]{0,95}")
_CODE = re.compile(r"[A-Za-z0-9_.:-]{1,128}")
_QUEUE_CAPACITY = 2048


def get_logger(module: str) -> logging.Logger:
    return logging.getLogger(f"{_LOGGER_PREFIX}{module}")


def _event(record: logging.LogRecord, project: str, service_name: str) -> dict:
    module = record.name
    application_event = (
        module.startswith(_LOGGER_PREFIX)
        and isinstance(record.msg, str)
        and _EVENT_NAME.fullmatch(record.msg)
        and not record.args
    )
    payload = {
        "timestamp": datetime.fromtimestamp(record.created, timezone.utc)
        .isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "schema_version": 1,
        "project": project,
        "service_name": service_name,
        "source": "api",
        "module": module.removeprefix(_LOGGER_PREFIX)[:128],
        "level": "WARN" if record.levelno == logging.WARNING else record.levelname,
        "event": record.msg if application_event else "library_log",
        "correlation_id": correlation_id.get() or str(uuid4()),
        "user_id": None,
        "organization_id": None,
    }
    if application_event:
        for key in ("http_method", "http_route", "duration_scope", "error_code"):
            value = getattr(record, key, None)
            if isinstance(value, str) and len(value) <= 256:
                payload[key] = value
        for key in ("status_code", "duration_ms", "dropped_events", "emission_failures"):
            value = getattr(record, key, None)
            if type(value) in (int, float) and 0 <= value < float("inf"):
                payload[key] = value

    if record.exc_info and record.exc_info[0] is not None:
        error_type, _, frame = record.exc_info
        payload["error_type"] = error_type.__name__[:128]
        frames = []
        while frame is not None and len(frames) < 24:
            code = frame.tb_frame.f_code
            frames.append({
                "file": Path(code.co_filename).name[:128],
                "function": code.co_name[:128],
                "line": frame.tb_lineno,
            })
            frame = frame.tb_next
        payload["stack_trace"] = frames
        if frame is not None:
            payload["stack_trace_truncated"] = True
    return payload


class _StdoutHandler(logging.Handler):
    def __init__(self):
        super().__init__()
        self.project = self._identity("LOG_PROJECT", "fastapi-template")
        self.service_name = self._identity("LOG_SERVICE_NAME", "fastapi-template-api")
        self.queue = Queue(maxsize=_QUEUE_CAPACITY)
        self.stopping = Event()
        self.dropped_events = 0
        self.emission_failures = 0
        self.thread = None
        self.pid = os.getpid()

    @staticmethod
    def _identity(variable: str, default: str) -> str:
        value = get_env_var(variable)
        return value if value and _CODE.fullmatch(value) else default

    def emit(self, record: logging.LogRecord):
        # logging.Handler serializes producers with its lock.
        try:
            if self.stopping.is_set():
                self.dropped_events += 1
                return
            if self.thread is None:
                thread = Thread(target=self._consume, name="json-log-writer", daemon=True)
                thread.start()
                self.thread = thread
            self.queue.put_nowait(_event(record, self.project, self.service_name))
        except Full:
            self.dropped_events += 1
        except Exception:
            self.emission_failures += 1

    def _write(self, payload: dict):
        try:
            line = json.dumps(payload, allow_nan=False, separators=(",", ":"))
            sys.stdout.write(line + "\n")
            sys.stdout.flush()
        except Exception:
            with self.lock:
                self.emission_failures += 1

    def _consume(self):
        next_report = monotonic() + 30
        reported = (0, 0)
        while not self.stopping.is_set() or not self.queue.empty():
            try:
                self._write(self.queue.get(timeout=0.1))
            except Empty:
                pass
            if monotonic() >= next_report or self.stopping.is_set():
                with self.lock:
                    stats = (self.dropped_events, self.emission_failures)
                if stats != reported:
                    record = logging.LogRecord(
                        "template.log.pipeline", logging.WARNING, "", 0,
                        "logging_pipeline_degraded", (), None,
                    )
                    payload = _event(record, self.project, self.service_name)
                    payload.update(dropped_events=stats[0], emission_failures=stats[1])
                    self._write(payload)
                    reported = stats
                next_report = monotonic() + 30

    def shutdown(self):
        with self.lock:
            self.stopping.set()
        if self.thread is not None:
            self.thread.join(timeout=2)


class _RepeatedASGIError(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if record.msg != "Exception in ASGI application\n" or not record.exc_info:
            return True
        return not getattr(record.exc_info[1], ASGI_ERROR_LOGGED, False)


_handler: _StdoutHandler | None = None
_asgi_error_filter = _RepeatedASGIError()


class _ProcessHandler(logging.Handler):
    """Select a writer lazily so forked workers each have their own queue."""

    def emit(self, record: logging.LogRecord):
        global _handler
        try:
            if _handler is None or _handler.pid != os.getpid():
                _handler = _StdoutHandler()
            _handler.handle(record)
        except Exception:
            pass


def _minimum_level() -> str:
    level = (get_env_var("LOG_LEVEL") or "INFO").upper()
    if level not in {"DEBUG", "INFO", "WARNING", "WARN", "ERROR", "CRITICAL"}:
        return "INFO"
    return level


_process_handler = _ProcessHandler()
_application_logger = logging.getLogger(_LOGGER_PREFIX.rstrip("."))
_application_logger.handlers = [_process_handler]
_application_logger.propagate = False
_application_logger.setLevel(_minimum_level())


def configure_logging():
    level = _minimum_level()
    _application_logger.setLevel(level)
    root = logging.getLogger()
    root.handlers = [_process_handler]
    root.setLevel(level)

    for name in ("uvicorn", "uvicorn.error", "gunicorn.error"):
        server_logger = logging.getLogger(name)
        server_logger.handlers = []
        server_logger.propagate = True
        server_logger.setLevel(logging.NOTSET)
    for name in ("uvicorn.access", "gunicorn.access"):
        access_logger = logging.getLogger(name)
        access_logger.handlers = [logging.NullHandler()]
        access_logger.propagate = False
    logging.getLogger("uvicorn.error").addFilter(_asgi_error_filter)


@atexit.register
def _shutdown_logging():
    if _handler is not None and _handler.pid == os.getpid():
        _handler.shutdown()
