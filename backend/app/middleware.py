import json
from typing import Any


class RequestBodyLimitExceeded(Exception):
    pass


class RequestBodyLimitMiddleware:
    """Enforce a streaming ASGI body cap before form parsers spool uploaded files."""

    def __init__(self, app, *, max_bytes: int) -> None:
        if max_bytes < 1:
            raise ValueError("max_bytes must be positive")
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: dict[str, Any], receive, send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        headers = dict(scope.get("headers", []))
        declared_size = headers.get(b"content-length")
        if declared_size is not None:
            try:
                declared_bytes = int(declared_size)
            except (TypeError, ValueError):
                await self._respond(send, 400, "Invalid Content-Length header.")
                return
            if declared_bytes < 0:
                await self._respond(send, 400, "Invalid Content-Length header.")
                return
            if declared_bytes > self.max_bytes:
                await self._respond(send, 413, "Request body exceeds the configured size limit.")
                return

        received_bytes = 0

        async def receive_with_limit():
            nonlocal received_bytes
            message = await receive()
            if message.get("type") == "http.request":
                received_bytes += len(message.get("body", b""))
                if received_bytes > self.max_bytes:
                    raise RequestBodyLimitExceeded
            return message

        try:
            await self.app(scope, receive_with_limit, send)
        except RequestBodyLimitExceeded:
            await self._respond(send, 413, "Request body exceeds the configured size limit.")

    async def _respond(self, send, status_code: int, detail: str) -> None:
        body = json.dumps({"detail": detail}).encode("utf-8")
        await send(
            {
                "type": "http.response.start",
                "status": status_code,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode("ascii")),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body, "more_body": False})
