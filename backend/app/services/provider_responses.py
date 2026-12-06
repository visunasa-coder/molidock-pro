"""Bounded readers for externally supplied molecular structure files."""

import requests
from fastapi import HTTPException


def read_limited_text_response(response, *, max_bytes: int, provider: str) -> str:
    """Read and close a streamed provider response without buffering beyond its limit."""
    try:
        headers = getattr(response, "headers", {})
        content_length = headers.get("Content-Length") if hasattr(headers, "get") else None
        if content_length is not None:
            try:
                announced_size = int(content_length)
            except (TypeError, ValueError):
                raise HTTPException(status_code=502, detail=f"{provider} returned an invalid structure response") from None
            if announced_size < 0 or announced_size > max_bytes:
                raise HTTPException(status_code=502, detail=f"{provider} structure exceeded the permitted size")

        iterator = getattr(response, "iter_content", None)
        if not callable(iterator):
            raise HTTPException(status_code=502, detail=f"{provider} returned an invalid structure response")

        chunks: list[bytes] = []
        total = 0
        for chunk in iterator(chunk_size=64 * 1024):
            if not isinstance(chunk, bytes):
                raise HTTPException(status_code=502, detail=f"{provider} returned an invalid structure response")
            total += len(chunk)
            if total > max_bytes:
                raise HTTPException(status_code=502, detail=f"{provider} structure exceeded the permitted size")
            chunks.append(chunk)

        encoding = getattr(response, "encoding", None) or "utf-8"
        try:
            return b"".join(chunks).decode(encoding, errors="strict")
        except (LookupError, UnicodeDecodeError) as exc:
            raise HTTPException(status_code=502, detail=f"{provider} returned an invalid structure response") from exc
    except requests.RequestException as exc:
        raise HTTPException(status_code=502, detail=f"{provider} structure download failed") from exc
    finally:
        close = getattr(response, "close", None)
        if callable(close):
            close()


def close_provider_response(response) -> None:
    close = getattr(response, "close", None)
    if callable(close):
        close()
