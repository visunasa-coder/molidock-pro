import asyncio
import json

from app.middleware import RequestBodyLimitMiddleware


def run_request(app, body_chunks: list[bytes], *, headers: list[tuple[bytes, bytes]] | None = None):
    async def invoke():
        messages = []
        chunks = iter(body_chunks)
        chunk_index = 0

        async def receive():
            nonlocal chunk_index
            try:
                body = next(chunks)
            except StopIteration:
                return {"type": "http.disconnect"}
            chunk_index += 1
            return {
                "type": "http.request",
                "body": body,
                "more_body": chunk_index < len(body_chunks),
            }

        async def send(message):
            messages.append(message)

        scope = {
            "type": "http",
            "method": "POST",
            "path": "/upload",
            "headers": headers or [],
        }
        await app(scope, receive, send)
        starts = [message for message in messages if message["type"] == "http.response.start"]
        bodies = [message.get("body", b"") for message in messages if message["type"] == "http.response.body"]
        return starts[0]["status"], b"".join(bodies)

    return asyncio.run(invoke())


def test_body_limit_rejects_declared_oversize_before_reading() -> None:
    calls = []

    async def downstream(_scope, _receive, send):
        calls.append("called")
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    middleware = RequestBodyLimitMiddleware(downstream, max_bytes=8)
    status, body = run_request(
        middleware,
        [b"123456789"],
        headers=[(b"content-length", b"9")],
    )

    assert status == 413
    assert json.loads(body)["detail"] == "Request body exceeds the configured size limit."
    assert calls == []


def test_body_limit_rejects_chunked_oversize_without_forwarding_overflow() -> None:
    received = []

    async def downstream(_scope, receive, send):
        while True:
            message = await receive()
            received.append(message.get("body", b""))
            if not message.get("more_body"):
                break
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    middleware = RequestBodyLimitMiddleware(downstream, max_bytes=8)
    status, body = run_request(middleware, [b"1234", b"56789"])

    assert status == 413
    assert json.loads(body)["detail"] == "Request body exceeds the configured size limit."
    assert received == [b"1234"]


def test_body_limit_allows_payload_at_or_below_configured_cap() -> None:
    async def downstream(_scope, receive, send):
        messages = []
        while True:
            message = await receive()
            messages.append(message.get("body", b""))
            if not message.get("more_body"):
                break
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"".join(messages)})

    middleware = RequestBodyLimitMiddleware(downstream, max_bytes=8)
    status, body = run_request(middleware, [b"1234", b"5678"])

    assert status == 200
    assert body == b"12345678"
