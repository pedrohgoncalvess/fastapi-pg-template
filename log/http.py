"""Observe HTTP outside Starlette's error handlers to capture the final status."""

import logging
from asyncio import CancelledError
from time import monotonic
from uuid import UUID, uuid4

from fastapi import FastAPI
from starlette.datastructures import Headers, MutableHeaders
from starlette.routing import Match
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from log import get_logger
from log.config import ASGI_ERROR_LOGGED, correlation_id


logger = get_logger("api.access")
_METHODS = frozenset("GET HEAD POST PUT PATCH DELETE OPTIONS CONNECT TRACE".split())
_HEADER = "X-Correlation-ID"


def _correlation_id(value: str | None) -> str:
    if value and len(value) <= 36:
        try:
            return str(UUID(value))
        except ValueError:
            pass
    return str(uuid4())


def _route_template(scope: Scope) -> str:
    route = scope.get("route")
    if route is not None:
        return getattr(route, "path", "<unmatched>")
    for candidate in getattr(scope.get("app"), "routes", ()):
        match, _ = candidate.matches(scope)
        if match in (Match.FULL, Match.PARTIAL):
            return getattr(candidate, "path", "<unmatched>")
    return "<unmatched>"


class HttpLoggingMiddleware:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        started = monotonic()
        request_id = _correlation_id(Headers(scope=scope).get(_HEADER))
        scope.setdefault("state", {})["correlation_id"] = request_id
        context_token = correlation_id.set(request_id)
        observed = False
        body_finished = False

        async def observe_send(message: Message):
            nonlocal observed, body_finished
            if message["type"] == "http.response.start" and not observed:
                observed = True
                MutableHeaders(scope=message)[_HEADER] = request_id
                duration_ms = (monotonic() - started) * 1000
                status_code = message["status"]
                level = (
                    logging.ERROR if status_code >= 500 else
                    logging.WARNING if status_code >= 400 else logging.INFO
                )
                try:
                    method = scope["method"]
                    logger.log(level, "http_request_completed", extra={
                        "http_method": method if method in _METHODS else "OTHER",
                        "http_route": _route_template(scope),
                        "status_code": status_code,
                        "duration_ms": duration_ms,
                        "duration_scope": "response_headers",
                    })
                except Exception:
                    # Route inspection and telemetry must preserve the response.
                    pass
            await send(message)
            if message["type"] == "http.response.body" and not message.get("more_body", False):
                body_finished = True

        try:
            await self.app(scope, receive, observe_send)
        except CancelledError:
            if not observed:
                logger.warning("http_request_aborted")
            raise
        except Exception as error:
            event = "http_stream_failed" if observed and not body_finished else "application_error"
            try:
                logger.exception(event)
                setattr(error, ASGI_ERROR_LOGGED, True)
            except Exception:
                pass
            raise
        finally:
            correlation_id.reset(context_token)


class LoggedFastAPI(FastAPI):
    def build_middleware_stack(self) -> ASGIApp:
        return HttpLoggingMiddleware(super().build_middleware_stack())
