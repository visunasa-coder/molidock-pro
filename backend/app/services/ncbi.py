import math
import json
import re
import xml.etree.ElementTree as ET
from typing import Any

import requests

from app.config import get_settings


RID_PATTERN = re.compile(r"RID\s*=\s*([A-Z0-9-]+)")
RTOE_PATTERN = re.compile(r"RTOE\s*=\s*(\d+)")
PROTEIN_RESIDUES = set("ACDEFGHIKLMNPQRSTVWY")
MAX_NCBI_BLAST_RESPONSE_BYTES = 10 * 1024 * 1024
MAX_NCBI_BLAST_HITS = 100
MAX_NCBI_SEARCH_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_NCBI_SUMMARY_RESPONSE_BYTES = 4 * 1024 * 1024


class NCBIServiceError(RuntimeError):
    pass


class NCBISequenceTooLongError(NCBIServiceError):
    pass


def search_proteins(
    query: str, *, limit: int = 10, organism: str | None = None, http_client: Any | None = None,
) -> list[dict]:
    if not isinstance(query, str) or not query.strip() or len(query) > 300:
        raise NCBIServiceError("NCBI protein search query is invalid.")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 20:
        raise NCBIServiceError("NCBI protein search limit is invalid.")
    settings = get_settings()
    client = http_client or requests
    common = _common_params()
    raw_query = query.strip()
    accession_match = re.fullmatch(r"[A-Za-z]{1,6}_?[0-9]{2,}(?:\.[0-9]+)?", raw_query)
    effective_organism = organism.strip() if isinstance(organism, str) and organism.strip() else None
    text_query = raw_query
    if not accession_match and effective_organism is None and re.search(r"\bhuman\b", raw_query, re.IGNORECASE):
        effective_organism = "Homo sapiens"
        text_query = re.sub(r"\bhuman\b", " ", raw_query, flags=re.IGNORECASE).strip()
    if effective_organism is not None and (
        len(effective_organism) > 120 or not re.fullmatch(r"[\w][\w .,'()-]{0,119}", effective_organism, re.UNICODE)
    ):
        raise NCBIServiceError("NCBI organism filter is invalid.")
    if accession_match:
        search_term = f'"{raw_query}"[Accession]'
    else:
        if not text_query:
            raise NCBIServiceError("NCBI protein search needs a protein name or gene symbol.")
        safe_phrase = text_query.replace('"', "")
        search_term = f'"{safe_phrase}"[Title]'
        if effective_organism:
            search_term += f' AND "{effective_organism}"[Organism]'

    try:
        search_payload = _get_json_response(
            client,
            f"{settings.ncbi_base_url.rstrip('/')}/esearch.fcgi",
            params={
                **common,
                "db": "protein",
                "term": search_term,
                "retmode": "json",
                "retmax": limit,
            },
            timeout=settings.ncbi_timeout_seconds,
            max_bytes=MAX_NCBI_SEARCH_RESPONSE_BYTES,
            provider="NCBI protein search",
        )
        search_result = search_payload.get("esearchresult") if isinstance(search_payload, dict) else None
        identifiers = search_result.get("idlist") if isinstance(search_result, dict) else None
        if (
            not isinstance(identifiers, list)
            or len(identifiers) > limit
            or any(not isinstance(item, str) or not re.fullmatch(r"[0-9]{1,20}", item) for item in identifiers)
            or len(identifiers) != len(set(identifiers))
        ):
            raise NCBIServiceError("NCBI returned an invalid protein search response.")
        if not identifiers:
            return []

        payload = _get_json_response(
            client,
            f"{settings.ncbi_base_url.rstrip('/')}/esummary.fcgi",
            params={
                **common,
                "db": "protein",
                "id": ",".join(identifiers),
                "retmode": "json",
            },
            timeout=settings.ncbi_timeout_seconds,
            max_bytes=MAX_NCBI_SUMMARY_RESPONSE_BYTES,
            provider="NCBI protein summary",
        )
        if not isinstance(payload, dict) or not isinstance(payload.get("result"), dict):
            raise NCBIServiceError("NCBI returned an invalid protein summary response.")
        summary = payload["result"]
        results = []
        for identifier in identifiers:
            item = summary.get(identifier)
            if not isinstance(item, dict):
                raise NCBIServiceError("NCBI returned an invalid protein summary response.")
            fields = {
                "accession": ("caption", 100),
                "accession_version": ("accessionversion", 120),
                "title": ("title", 2000),
                "organism": ("organism", 255),
                "updated": ("updatedate", 100),
            }
            normalized = {}
            for output_field, (source_field, maximum) in fields.items():
                value = item.get(source_field, "")
                if not isinstance(value, str) or len(value) > maximum:
                    raise NCBIServiceError("NCBI returned an invalid protein summary response.")
                normalized[output_field] = value
            length = item.get("slen")
            if length is not None and (
                isinstance(length, bool)
                or not isinstance(length, int)
                or not 1 <= length <= 100_000_000
            ):
                raise NCBIServiceError("NCBI returned an invalid protein summary response.")
            results.append(
                {
                    "uid": identifier,
                    **normalized,
                    "length": length,
                }
            )
        query_words = [word.casefold() for word in re.findall(r"[A-Za-z0-9]+", text_query) if word.casefold() not in {"human", "protein", "gene"}]
        for item in results:
            accession_exact = bool(accession_match and raw_query.casefold() in {
                item["accession"].casefold(), item["accession_version"].casefold(),
            })
            organism_match = bool(effective_organism and item["organism"].casefold() == effective_organism.casefold())
            title_words = set(re.findall(r"[A-Za-z0-9]+", item["title"].casefold()))
            matched_words = [word for word in query_words if word in title_words]
            reasons = []
            if accession_exact:
                reasons.append("exact_accession_match")
            if organism_match:
                reasons.append("organism_exact_match")
            if query_words and len(matched_words) == len(query_words):
                reasons.append("all_query_terms_in_title")
            elif matched_words:
                reasons.append("some_query_terms_in_title")
            item["match_reasons"] = reasons
            item["requires_researcher_confirmation"] = True
            item["relevance_category"] = "exact_accession" if accession_exact else "organism_and_title_match" if organism_match and "all_query_terms_in_title" in reasons else "title_match" if reasons else "provider_candidate"
        results.sort(key=lambda item: (
            item["relevance_category"] == "exact_accession",
            "organism_exact_match" in item["match_reasons"],
            "all_query_terms_in_title" in item["match_reasons"],
        ), reverse=True)
        return results
    except requests.RequestException:
        raise NCBIServiceError("NCBI protein search request failed.") from None


def fetch_protein_fasta(accession: str, *, http_client: Any | None = None) -> dict:
    settings = get_settings()
    client = http_client or requests
    response = None
    try:
        response = client.get(
            f"{settings.ncbi_base_url.rstrip('/')}/efetch.fcgi",
            params={
                **_common_params(),
                "db": "protein",
                "id": accession,
                "rettype": "fasta",
                "retmode": "text",
            },
            timeout=settings.ncbi_timeout_seconds,
            stream=True,
        )
        response.raise_for_status()
    except requests.RequestException:
        close = getattr(response, "close", None)
        if callable(close):
            close()
        raise NCBIServiceError("NCBI protein fetch request failed.") from None

    fasta_byte_limit = min(
        MAX_NCBI_BLAST_RESPONSE_BYTES,
        max(64 * 1024, settings.vaccine_max_sequence_aa * 4 + 64 * 1024),
    )
    fasta = _read_limited_response(
        response,
        provider="NCBI protein",
        max_bytes=fasta_byte_limit,
    ).strip()
    lines = [line.strip() for line in fasta.splitlines() if line.strip()]
    if not lines or not lines[0].startswith(">"):
        raise NCBIServiceError("NCBI did not return a protein FASTA record.")
    if len([line for line in lines if line.startswith(">")]) != 1:
        raise NCBIServiceError("NCBI returned more than one protein FASTA record.")
    header = lines[0][1:].strip()
    if not header:
        raise NCBIServiceError("NCBI returned a protein FASTA record without an identifier.")
    reported_accession = header.split(maxsplit=1)[0]
    requested_accession = accession.strip()
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", requested_accession):
        raise NCBIServiceError("NCBI protein accession is invalid.")
    if reported_accession.casefold() != requested_accession.casefold():
        raise NCBIServiceError("NCBI returned a different protein accession than requested.")
    organism_match = re.search(r"\[([^\[\]]{2,120})\]\s*$", header)
    sequence = "".join(lines[1:]).replace(" ", "").replace("\t", "").upper()
    if not sequence or set(sequence) - PROTEIN_RESIDUES:
        raise NCBIServiceError("NCBI returned an empty or unsupported protein sequence.")
    if len(sequence) > settings.vaccine_max_sequence_aa:
        raise NCBISequenceTooLongError(
            f"NCBI protein sequence exceeds the configured {settings.vaccine_max_sequence_aa:,}-amino-acid limit."
        )
    return {
        "accession": reported_accession,
        "organism": organism_match.group(1) if organism_match else None,
        "length": len(sequence),
        "header": header,
        "fasta": fasta,
        "sequence": sequence,
        "provider": "NCBI Protein",
        "providerUrl": f"https://www.ncbi.nlm.nih.gov/protein/{accession}",
    }


def submit_blastp(
    sequence: str,
    *,
    database: str = "swissprot",
    hitlist_size: int = 20,
    http_client: Any | None = None,
) -> dict:
    settings = get_settings()
    client = http_client or requests
    payload = {
        "CMD": "Put",
        "PROGRAM": "blastp",
        "DATABASE": database,
        "QUERY": sequence,
        "HITLIST_SIZE": hitlist_size,
        "FORMAT_TYPE": "XML2",
        "TOOL": settings.ncbi_tool,
    }
    if settings.ncbi_email:
        payload["EMAIL"] = settings.ncbi_email

    try:
        response = client.post(
            settings.ncbi_blast_url,
            data=payload,
            timeout=settings.ncbi_timeout_seconds,
        )
        response.raise_for_status()
    except requests.RequestException:
        raise NCBIServiceError("NCBI BLAST submission request failed.") from None

    rid_match = RID_PATTERN.search(response.text)
    rtoe_match = RTOE_PATTERN.search(response.text)
    if not rid_match:
        raise NCBIServiceError("NCBI BLAST did not return a valid request ID.")
    return {
        "rid": rid_match.group(1),
        "estimatedSeconds": int(rtoe_match.group(1)) if rtoe_match else None,
        "database": database,
        "provider": "NCBI BLAST",
        "providerUrl": "https://blast.ncbi.nlm.nih.gov/",
        "pollAfterSeconds": 60,
    }


def get_blastp_result(rid: str, *, http_client: Any | None = None) -> dict:
    if not isinstance(rid, str) or not re.fullmatch(r"[A-Z0-9-]{1,64}", rid):
        raise NCBIServiceError("NCBI BLAST request ID is invalid.")
    settings = get_settings()
    client = http_client or requests
    status_response = None
    try:
        status_response = client.get(
            settings.ncbi_blast_url,
            params={"CMD": "Get", "RID": rid, "FORMAT_OBJECT": "SearchInfo"},
            timeout=settings.ncbi_timeout_seconds,
            stream=True,
        )
        status_response.raise_for_status()
        text = _read_limited_response(status_response, provider="NCBI BLAST")
    except NCBIServiceError:
        raise
    except requests.RequestException:
        close = getattr(status_response, "close", None)
        if callable(close):
            close()
        raise NCBIServiceError("NCBI BLAST status request failed.") from None

    if "Status=WAITING" in text:
        return {"rid": rid, "status": "waiting", "hits": []}
    if "Status=FAILED" in text:
        return {"rid": rid, "status": "failed", "hits": []}
    if "Status=UNKNOWN" in text:
        return {"rid": rid, "status": "expired", "hits": []}
    if "ThereAreHits=no" in text:
        return {"rid": rid, "status": "completed", "hits": []}

    result_response = None
    try:
        result_response = client.get(
            settings.ncbi_blast_url,
            params={"CMD": "Get", "RID": rid, "FORMAT_TYPE": "XML"},
            timeout=settings.ncbi_timeout_seconds,
            stream=True,
        )
        result_response.raise_for_status()
        result_text = _read_limited_response(result_response, provider="NCBI BLAST")
        hits = parse_blast_xml(result_text)
    except (requests.RequestException, ET.ParseError):
        close = getattr(result_response, "close", None)
        if callable(close):
            close()
        raise NCBIServiceError("NCBI BLAST result retrieval failed.") from None
    return {"rid": rid, "status": "completed", "hits": hits}


def parse_blast_xml(text: str) -> list[dict]:
    if re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", text, flags=re.IGNORECASE):
        raise NCBIServiceError("NCBI BLAST XML declarations are not permitted.")
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        raise NCBIServiceError("NCBI BLAST returned malformed XML results.") from None
    query_length_text = root.findtext(".//Iteration_query-len")
    query_length = None
    if query_length_text is not None:
        try:
            query_length = int(query_length_text)
        except (TypeError, ValueError):
            raise NCBIServiceError("NCBI BLAST returned invalid query length data.") from None
        if query_length <= 0:
            raise NCBIServiceError("NCBI BLAST returned invalid query length data.")

    hit_elements = root.findall(".//Hit")
    if len(hit_elements) > MAX_NCBI_BLAST_HITS:
        raise NCBIServiceError("NCBI BLAST returned too many hit records.")
    hits = []
    for hit in hit_elements:
        best_hsp = hit.find("./Hit_hsps/Hsp")
        if best_hsp is None:
            continue
        align_length = _xml_int(best_hsp, "Hsp_align-len")
        identities = _xml_int(best_hsp, "Hsp_identity")
        positives = _xml_int(best_hsp, "Hsp_positive")
        gaps = _xml_int(best_hsp, "Hsp_gaps")
        hit_length = _xml_int(hit, "Hit_len")
        query_start = _xml_int(best_hsp, "Hsp_query-from")
        query_end = _xml_int(best_hsp, "Hsp_query-to")
        subject_start = _xml_int(best_hsp, "Hsp_hit-from")
        subject_end = _xml_int(best_hsp, "Hsp_hit-to")
        evalue = _xml_float(best_hsp, "Hsp_evalue")
        bit_score = _xml_float(best_hsp, "Hsp_bit-score")
        if (
            align_length <= 0
            or hit_length <= 0
            or not 0 <= identities <= positives <= align_length
            or not 0 <= gaps <= align_length
            or min(query_start, query_end, subject_start, subject_end) < 1
            or query_end < query_start
            or query_length is not None and query_end > query_length
            or subject_end < subject_start
            or subject_end > hit_length
            or evalue < 0
            or bit_score < 0
        ):
            raise NCBIServiceError("NCBI BLAST returned invalid alignment values.")
        hits.append(
            {
                "accession": _xml_text(hit, "Hit_accession"),
                "title": _xml_text(hit, "Hit_def"),
                "length": hit_length,
                "evalue": evalue,
                "bitScore": bit_score,
                "identityPercent": round((identities / align_length) * 100, 2)
                if align_length
                else 0,
                "positivePercent": round((positives / align_length) * 100, 2)
                if align_length
                else 0,
                "gapPercent": round((gaps / align_length) * 100, 2) if align_length else 0,
                "alignmentLength": align_length,
                "queryStart": query_start,
                "queryEnd": query_end,
                "subjectStart": subject_start,
                "subjectEnd": subject_end,
            }
        )
    return hits


def _read_limited_response(
    response,
    *,
    provider: str,
    max_bytes: int = MAX_NCBI_BLAST_RESPONSE_BYTES,
) -> str:
    try:
        headers = getattr(response, "headers", {})
        content_length = headers.get("Content-Length") if hasattr(headers, "get") else None
        if content_length is not None:
            try:
                announced = int(content_length)
            except (TypeError, ValueError):
                raise NCBIServiceError(f"{provider} returned an invalid response length.") from None
            if announced < 0 or announced > max_bytes:
                raise NCBIServiceError(f"{provider} response exceeded the permitted size.")

        iterator = getattr(response, "iter_content", None)
        if callable(iterator):
            chunks: list[bytes] = []
            total = 0
            for chunk in iterator(chunk_size=64 * 1024):
                if not isinstance(chunk, bytes):
                    raise NCBIServiceError(f"{provider} returned an invalid response body.")
                total += len(chunk)
                if total > max_bytes:
                    raise NCBIServiceError(f"{provider} response exceeded the permitted size.")
                chunks.append(chunk)
            encoding = getattr(response, "encoding", None) or "utf-8"
            try:
                return b"".join(chunks).decode(encoding, errors="strict")
            except (LookupError, UnicodeDecodeError):
                raise NCBIServiceError(f"{provider} returned an invalid text response.") from None

        text = getattr(response, "text", None)
        if not isinstance(text, str) or len(text.encode("utf-8")) > max_bytes:
            raise NCBIServiceError(f"{provider} response exceeded the permitted size.")
        return text
    except requests.RequestException:
        raise NCBIServiceError(f"{provider} response download failed.") from None
    finally:
        close = getattr(response, "close", None)
        if callable(close):
            close()


def _common_params() -> dict[str, str]:
    settings = get_settings()
    params = {"tool": settings.ncbi_tool}
    if settings.ncbi_email:
        params["email"] = settings.ncbi_email
    if settings.ncbi_api_key:
        params["api_key"] = settings.ncbi_api_key
    return params


def _get_json_response(
    client: Any,
    url: str,
    *,
    params: dict,
    timeout: int,
    max_bytes: int,
    provider: str,
) -> dict:
    response = None
    try:
        response = client.get(url, params=params, timeout=timeout, stream=True)
        response.raise_for_status()
        text = _read_limited_response(response, provider=provider, max_bytes=max_bytes)
    except NCBIServiceError:
        raise
    except requests.RequestException:
        close = getattr(response, "close", None)
        if callable(close):
            close()
        raise NCBIServiceError(f"{provider} request failed.") from None
    try:
        payload = json.loads(text)
    except (TypeError, ValueError):
        raise NCBIServiceError(f"{provider} returned invalid JSON.") from None
    if not isinstance(payload, dict):
        raise NCBIServiceError(f"{provider} returned invalid JSON.")
    return payload


def _xml_text(element: ET.Element, path: str) -> str:
    value = element.findtext(path)
    return value.strip() if value else ""


def _xml_int(element: ET.Element, path: str) -> int:
    value = _xml_text(element, path)
    try:
        return int(value)
    except ValueError:
        raise NCBIServiceError("NCBI BLAST returned invalid integer alignment data.") from None


def _xml_float(element: ET.Element, path: str) -> float:
    value = _xml_text(element, path)
    try:
        parsed = float(value)
    except ValueError:
        raise NCBIServiceError("NCBI BLAST returned invalid numeric alignment data.") from None
    if not math.isfinite(parsed):
        raise NCBIServiceError("NCBI BLAST returned non-finite numeric alignment data.")
    return parsed
