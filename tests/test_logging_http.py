import asyncio
import json
from uuid import UUID, uuid4

import pytest
from starlette.datastructures import Headers

from log.config import _StdoutHandler
from log.http import LoggedFastAPI, logger


async def request(app, path, *, correlation=None, query=b"", error=None):
    scope = {
        "type": "http",
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "query_string": query,
        "headers": [(b"x-correlation-id", correlation.encode())] if correlation else [],
    }
    messages = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        messages.append(message)

    if error is not None:
        with pytest.raises(error):
            await app(scope, receive, send)
    else:
        await app(scope, receive, send)
    start, = [message for message in messages if message["type"] == "http.response.start"]
    return start["status"], Headers(scope=start)["X-Correlation-ID"]


def test_access_events_use_final_status_and_safe_request_fields(monkeypatch, capsys):
    app = LoggedFastAPI()

    @app.get("/items/{item_id}")
    async def get_item(item_id: str):
        return {"item": item_id}

    @app.get("/fail")
    async def fail():
        raise RuntimeError("private error message with a token\nand a second line")

    handler = _StdoutHandler()
    monkeypatch.setattr(logger, "handlers", [handler])
    monkeypatch.setattr(logger, "propagate", False)
    monkeypatch.setattr(logger, "level", 20)
    request_id = str(uuid4())

    async def exercise_requests():
        return await asyncio.gather(
            request(app, "/items/private-item", correlation=request_id, query=b"secret=private-query"),
            request(app, "/private-missing", correlation="invalid-private-correlation"),
            request(app, "/fail", error=RuntimeError),
        )

    try:
        ok, missing, failed = asyncio.run(exercise_requests())
    finally:
        handler.shutdown()

    assert [ok[0], missing[0], failed[0]] == [200, 404, 500]
    assert ok[1] == request_id
    assert str(UUID(missing[1])) == missing[1]
    assert len({ok[1], missing[1], failed[1]}) == 3

    output = capsys.readouterr().out
    assert "private-" not in output
    assert "private error" not in output
    events = [json.loads(line) for line in output.splitlines()]
    accesses = [event for event in events if event["event"] == "http_request_completed"]
    assert sorted(
        (event["http_route"], event["status_code"], event["level"]) for event in accesses
    ) == [("/fail", 500, "ERROR"), ("/items/{item_id}", 200, "INFO"), ("<unmatched>", 404, "WARN")]
    assert {event["status_code"]: event["correlation_id"] for event in accesses} == dict(
        (ok, missing, failed),
    )
    for event in accesses:
        assert event["timestamp"].endswith("Z")
        assert event["schema_version"] == 1
        assert event["user_id"] is None
        assert event["organization_id"] is None
        assert event["http_method"] == "GET"
        assert event["duration_ms"] >= 0
        assert event["duration_scope"] == "response_headers"

    errors = [event for event in events if event["event"] == "application_error"]
    assert len(errors) == 1
    assert errors[0]["correlation_id"] == failed[1]
    assert errors[0]["error_type"] == "RuntimeError"
    assert {"file", "function", "line"} == errors[0]["stack_trace"][0].keys()
