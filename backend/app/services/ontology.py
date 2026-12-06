"""Bounded disease-term search against the public EMBL-EBI OLS API."""

import json
import math
import re
import threading
from urllib.parse import quote

import requests


OLS_SEARCH_URL = "https://www.ebi.ac.uk/ols4/api/search"
OLS_TERM_BASE_URL = "https://www.ebi.ac.uk/ols4/ontologies/mondo/terms"
OLS_TIMEOUT_SECONDS = 10
OLS_MAX_RESPONSE_BYTES = 1_000_000
OLS_MAX_RESULTS = 10
_OLS_REQUEST_SLOTS = threading.BoundedSemaphore(4)


class OntologyProviderError(RuntimeError):
    """Provider transport or response failure with no raw body or user data echo."""


def _read_json(response) -> dict:
    try:
        announced = response.headers.get("Content-Length")
        if announced is not None and int(announced) > OLS_MAX_RESPONSE_BYTES:
            raise OntologyProviderError("MONDO search response exceeded the permitted size.")
        chunks = []
        total = 0
        for chunk in response.iter_content(chunk_size=64 * 1024):
            if not isinstance(chunk, bytes):
                raise OntologyProviderError("MONDO search returned an invalid response body.")
            total += len(chunk)
            if total > OLS_MAX_RESPONSE_BYTES:
                raise OntologyProviderError("MONDO search response exceeded the permitted size.")
            chunks.append(chunk)
        try:
            payload = json.loads(b"".join(chunks).decode(response.encoding or "utf-8"))
        except (UnicodeDecodeError, LookupError, ValueError):
            raise OntologyProviderError("MONDO search returned invalid JSON.") from None
        if not isinstance(payload, dict):
            raise OntologyProviderError("MONDO search returned an invalid response.")
        return payload
    except (TypeError, ValueError):
        raise OntologyProviderError("MONDO search returned an invalid response length.") from None
    finally:
        close = getattr(response, "close", None)
        if callable(close):
            close()


def search_mondo_diseases(query: str, *, http_client=None) -> dict:
    if not isinstance(query, str) or not 2 <= len(query.strip()) <= 200:
        raise OntologyProviderError("Disease query must contain 2 to 200 characters.")
    normalized = query.strip()
    if not re.fullmatch(r"[\w][\w .,'()/-]{0,199}", normalized, re.UNICODE):
        raise OntologyProviderError("Disease query contains unsupported characters.")
    client = http_client or requests
    if not _OLS_REQUEST_SLOTS.acquire(timeout=OLS_TIMEOUT_SECONDS):
        raise OntologyProviderError("MONDO search is busy; retry later.")
    response = None
    try:
        response = client.get(
            OLS_SEARCH_URL,
            params={"q": normalized, "ontology": "mondo", "rows": OLS_MAX_RESULTS, "start": 0},
            headers={"Accept": "application/json"},
            timeout=OLS_TIMEOUT_SECONDS,
            stream=True,
        )
        response.raise_for_status()
        payload = _read_json(response)
    except requests.RequestException:
        if response is not None:
            close = getattr(response, "close", None)
            if callable(close):
                close()
        raise OntologyProviderError("MONDO search request failed or timed out.") from None
    finally:
        _OLS_REQUEST_SLOTS.release()

    raw_docs = payload.get("response", {}).get("docs") if isinstance(payload.get("response"), dict) else None
    if not isinstance(raw_docs, list) or len(raw_docs) > OLS_MAX_RESULTS:
        raise OntologyProviderError("MONDO search returned an unsupported response structure.")
    results = []
    for item in raw_docs:
        if not isinstance(item, dict):
            continue
        label, identifier, iri = item.get("label"), item.get("obo_id"), item.get("iri")
        if not isinstance(label, str) or not label.strip() or len(label) > 500:
            continue
        if not isinstance(identifier, str) or not re.fullmatch(r"MONDO:[0-9]{7,9}", identifier):
            continue
        if not isinstance(iri, str) or len(iri) > 1000 or not iri.startswith("http://purl.obolibrary.org/obo/MONDO_"):
            continue
        raw_synonyms = item.get("synonym", item.get("synonyms", []))
        if isinstance(raw_synonyms, str):
            raw_synonyms = [raw_synonyms]
        synonyms = list(dict.fromkeys(value.strip()[:300] for value in raw_synonyms[:30] if isinstance(value, str) and value.strip())) if isinstance(raw_synonyms, list) else []
        raw_description = item.get("description", [])
        if isinstance(raw_description, str):
            raw_description = [raw_description]
        description = next((value.strip()[:2000] for value in raw_description if isinstance(value, str) and value.strip()), "") if isinstance(raw_description, list) else ""
        score = item.get("score")
        if isinstance(score, bool) or not isinstance(score, (int, float)) or not math.isfinite(score):
            score = None
        results.append({
            "label": label.strip(),
            "obo_id": identifier,
            "short_form": item.get("short_form") if isinstance(item.get("short_form"), str) else identifier.split(":", 1)[1],
            "iri": iri,
            "ontology_name": "MONDO",
            "synonyms": synonyms,
            "description": description,
            "score": score,
            "source_url": f"{OLS_TERM_BASE_URL}?iri={quote(iri, safe='')}",
            "requires_researcher_confirmation": True,
        })
    return {
        "provider": "EMBL-EBI Ontology Lookup Service",
        "ontology": "MONDO",
        "query": normalized,
        "results": results,
        "ambiguous": len(results) > 1,
        "retrieval_method": "OLS4 search API, restricted to MONDO, first 10 ranked terms",
        "limitations": "Search ranking is a candidate list, not a confirmed disease identity or clinical interpretation. The researcher must select and verify the correct term.",
    }
