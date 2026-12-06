"""Bounded Open Targets disease-to-target association lookup."""

import json
import math
import re
import threading

import requests


OPEN_TARGETS_GRAPHQL_URL = "https://api.platform.opentargets.org/api/v4/graphql"
OPEN_TARGETS_TIMEOUT_SECONDS = 12
OPEN_TARGETS_MAX_RESPONSE_BYTES = 1_000_000
OPEN_TARGETS_MAX_TARGETS = 10
_REQUEST_SLOTS = threading.BoundedSemaphore(3)
_DISEASE_TARGET_QUERY = """
query DiseaseTargetAssociations($diseaseId: String!, $size: Int!) {
  disease(efoId: $diseaseId) {
    id
    name
    associatedTargets(page: {index: 0, size: $size}) {
      rows {
        score
        target { id approvedSymbol approvedName }
      }
    }
  }
}
"""


class OpenTargetsProviderError(RuntimeError):
    """Provider transport or response failure without exposing raw payloads."""


def _read_json(response) -> dict:
    try:
        length = response.headers.get("Content-Length")
        if length is not None and int(length) > OPEN_TARGETS_MAX_RESPONSE_BYTES:
            raise OpenTargetsProviderError("Open Targets response exceeded the permitted size.")
        chunks = []
        total = 0
        for chunk in response.iter_content(chunk_size=64 * 1024):
            if not isinstance(chunk, bytes):
                raise OpenTargetsProviderError("Open Targets returned an invalid response body.")
            total += len(chunk)
            if total > OPEN_TARGETS_MAX_RESPONSE_BYTES:
                raise OpenTargetsProviderError("Open Targets response exceeded the permitted size.")
            chunks.append(chunk)
        try:
            payload = json.loads(b"".join(chunks).decode(response.encoding or "utf-8"))
        except (UnicodeDecodeError, LookupError, ValueError):
            raise OpenTargetsProviderError("Open Targets returned invalid JSON.") from None
        if not isinstance(payload, dict):
            raise OpenTargetsProviderError("Open Targets returned an invalid response.")
        return payload
    except (TypeError, ValueError):
        raise OpenTargetsProviderError("Open Targets returned an invalid response length.") from None
    finally:
        close = getattr(response, "close", None)
        if callable(close):
            close()


def search_disease_targets(mondo_id: str, *, http_client=None) -> dict:
    if not isinstance(mondo_id, str) or not re.fullmatch(r"MONDO:[0-9]{7,9}", mondo_id):
        raise OpenTargetsProviderError("A researcher-confirmed MONDO identifier is required.")
    client = http_client or requests
    if not _REQUEST_SLOTS.acquire(timeout=OPEN_TARGETS_TIMEOUT_SECONDS):
        raise OpenTargetsProviderError("Open Targets lookup is busy; retry later.")
    response = None
    try:
        response = client.post(
            OPEN_TARGETS_GRAPHQL_URL,
            json={
                "query": _DISEASE_TARGET_QUERY,
                "variables": {"diseaseId": mondo_id.replace(":", "_"), "size": OPEN_TARGETS_MAX_TARGETS},
            },
            headers={"Accept": "application/json"},
            timeout=OPEN_TARGETS_TIMEOUT_SECONDS,
            stream=True,
        )
        response.raise_for_status()
        payload = _read_json(response)
    except requests.RequestException:
        if response is not None:
            close = getattr(response, "close", None)
            if callable(close):
                close()
        raise OpenTargetsProviderError("Open Targets request failed or timed out.") from None
    finally:
        _REQUEST_SLOTS.release()

    errors = payload.get("errors")
    if isinstance(errors, list) and errors:
        raise OpenTargetsProviderError("Open Targets could not resolve this disease query.")
    data = payload.get("data")
    disease = data.get("disease") if isinstance(data, dict) else None
    if disease is None:
        return {
            "provider": "Open Targets Platform",
            "disease_id": mondo_id,
            "disease_name": None,
            "results": [],
            "limitations": "No Open Targets disease entity was returned for the confirmed MONDO identifier; this is not evidence that no associations exist.",
        }
    if not isinstance(disease, dict) or disease.get("id") != mondo_id.replace(":", "_"):
        raise OpenTargetsProviderError("Open Targets returned an unexpected disease identity.")
    disease_name = disease.get("name")
    if not isinstance(disease_name, str) or not disease_name.strip() or len(disease_name) > 300:
        raise OpenTargetsProviderError("Open Targets returned invalid disease metadata.")
    associated = disease.get("associatedTargets")
    rows = associated.get("rows") if isinstance(associated, dict) else None
    if not isinstance(rows, list) or len(rows) > OPEN_TARGETS_MAX_TARGETS:
        raise OpenTargetsProviderError("Open Targets returned an unsupported target-association response.")

    results = []
    for row in rows:
        target = row.get("target") if isinstance(row, dict) else None
        target_id = target.get("id") if isinstance(target, dict) else None
        symbol = target.get("approvedSymbol") if isinstance(target, dict) else None
        name = target.get("approvedName") if isinstance(target, dict) else None
        score = row.get("score") if isinstance(row, dict) else None
        if not isinstance(target_id, str) or not re.fullmatch(r"ENSG[0-9]{11}", target_id):
            continue
        if not isinstance(symbol, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,40}", symbol):
            continue
        if not isinstance(name, str) or not name.strip() or len(name) > 300:
            continue
        if isinstance(score, bool) or not isinstance(score, (int, float)) or not math.isfinite(score) or not 0 <= score <= 1:
            continue
        results.append({
            "target_id": target_id,
            "gene_symbol": symbol,
            "target_name": name.strip(),
            "association_score": score,
            "association_score_interpretation": "Open Targets aggregate association score; not a probability of therapeutic success or evidence of target suitability.",
            "organism": "Homo sapiens",
            "disease_id": mondo_id,
            "disease_name": disease_name.strip(),
            "source_url": f"https://platform.opentargets.org/disease/{mondo_id.replace(':', '_')}/associations",
            "target_source_url": f"https://platform.opentargets.org/target/{target_id}",
            "requires_researcher_review": True,
        })
    return {
        "provider": "Open Targets Platform",
        "disease_id": mondo_id,
        "disease_name": disease_name.strip(),
        "results": results,
        "limitations": "Platform associations may include direct and ontology-propagated evidence. Aggregate scores rank association evidence; they do not establish causality, therapeutic target suitability, or efficacy.",
    }
