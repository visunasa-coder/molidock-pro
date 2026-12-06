"""Bounded Crossref DOI metadata lookup; does not retrieve full text or abstracts."""

import re
from urllib.parse import quote

import requests

from app.config import get_settings
from app.services.ncbi import NCBIServiceError, _get_json_response


DOI_PATTERN = re.compile(r"^10\.\d{4,9}/[-._;()/:A-Z0-9]+$", re.IGNORECASE)


def resolve_doi(doi: str, *, http_client=None) -> dict:
    if not isinstance(doi, str):
        raise ValueError("DOI is invalid.")
    value = doi.strip()
    value = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", value, flags=re.IGNORECASE)
    if len(value) > 255 or not DOI_PATTERN.fullmatch(value) or ".." in value:
        raise ValueError("DOI is invalid.")

    settings = get_settings()
    client = http_client or requests
    try:
        payload = _get_json_response(
            client,
            f"https://api.crossref.org/works/{quote(value, safe='')}",
            params={}, timeout=settings.ncbi_timeout_seconds, max_bytes=512 * 1024,
            provider="Crossref DOI lookup",
        )
    except NCBIServiceError as exc:
        raise RuntimeError(str(exc)) from None
    message = payload.get("message")
    if not isinstance(message, dict):
        raise ValueError("Crossref returned invalid DOI metadata.")
    returned_doi = message.get("DOI")
    if not isinstance(returned_doi, str) or returned_doi.casefold() != value.casefold():
        raise ValueError("Crossref returned metadata for a different DOI.")

    title = message.get("title")
    title = title[0] if isinstance(title, list) and title and isinstance(title[0], str) else ""
    if not title or len(title) > 1000:
        raise ValueError("Crossref returned invalid citation metadata.")
    authors = []
    raw_authors = message.get("author")
    if isinstance(raw_authors, list):
        for author in raw_authors[:30]:
            if not isinstance(author, dict):
                continue
            given = author.get("given", "")
            family = author.get("family", "")
            parts = [item.strip() for item in (given, family) if isinstance(item, str) and item.strip()]
            if parts:
                authors.append(" ".join(parts)[:200])

    issued = message.get("published-print") or message.get("published-online") or message.get("issued")
    year = None
    date_parts = issued.get("date-parts") if isinstance(issued, dict) else None
    if isinstance(date_parts, list) and date_parts and isinstance(date_parts[0], list) and date_parts[0]:
        candidate = date_parts[0][0]
        if isinstance(candidate, int) and not isinstance(candidate, bool) and 1600 <= candidate <= 2100:
            year = candidate
    container = message.get("container-title")
    journal = container[0][:300] if isinstance(container, list) and container and isinstance(container[0], str) else ""
    publisher = message.get("publisher", "")
    if not isinstance(publisher, str):
        publisher = ""
    return {
        "source_identifier": value,
        "title": " ".join(title.split()),
        "url": f"https://doi.org/{quote(value, safe='/():;._-')}",
        "year": year,
        "snippet": "",
        "metadata": {
            "source": "Crossref", "authors": authors, "journal": journal,
            "publisher": publisher[:300], "full_text_ingested": False,
        },
    }
