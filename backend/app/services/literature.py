"""Bounded PubMed metadata and abstract retrieval; no full-text scraping."""

import re
import xml.etree.ElementTree as ET

import requests

from app.config import get_settings
from app.services.ncbi import MAX_NCBI_SEARCH_RESPONSE_BYTES, _common_params, _get_json_response, _read_limited_response


_OFFICIAL_PUBMED_DOCTYPE = re.compile(
    r'\A(?P<prefix>\s*(?:<\?xml\b[^?]*\?>\s*)?)'
    r'<!DOCTYPE\s+PubmedArticleSet\s+PUBLIC\s+'
    r'"-//NLM//DTD PubMedArticle,\s+[^"\r\n]{1,100}//EN"\s+'
    r'"https://dtd\.nlm\.nih\.gov/ncbi/pubmed/out/pubmed_\d{6}\.dtd"\s*>\s*',
    re.IGNORECASE,
)
_XML_DTD_OR_ENTITY = re.compile(r"<!\s*(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)


def _strip_official_pubmed_doctype(xml_text: str) -> str:
    """Remove only NCBI's canonical external declaration; never parse DTD/entity content."""
    if not _XML_DTD_OR_ENTITY.search(xml_text):
        return xml_text
    safe_text, removed = _OFFICIAL_PUBMED_DOCTYPE.subn(
        lambda match: match.group("prefix"), xml_text, count=1,
    )
    if removed != 1 or _XML_DTD_OR_ENTITY.search(safe_text):
        raise ValueError("PubMed returned unsafe XML.")
    return safe_text


def build_pubmed_query(
    query: str, *, year_from: int | None = None, year_to: int | None = None,
    organism: str | None = None, disease: str | None = None,
    compound: str | None = None, target: str | None = None,
) -> str:
    if not isinstance(query, str) or not query.strip() or len(query) > 300:
        raise ValueError("Literature query must contain 1 to 300 characters.")
    filters = (
        ("organism", organism, "Organism"),
        ("disease", disease, "MeSH Terms"),
        ("compound", compound, "Substance Name"),
        ("target", target, "Title/Abstract"),
    )
    cleaned_filters = {}
    for name, value, _field in filters:
        if value is None:
            continue
        if not isinstance(value, str) or not re.fullmatch(r"[\w][\w .,'()-]{0,119}", value.strip(), re.UNICODE):
            raise ValueError(f"{name.title()} filter must be a plain name of at most 120 characters.")
        cleaned_filters[name] = value.strip()
    if not cleaned_filters and year_from is None and year_to is None:
        return query.strip()
    terms = [f"({query.strip()})"]
    for name, _value, field in filters:
        if name in cleaned_filters:
            terms.append(f'"{cleaned_filters[name]}"[{field}]')
    if (year_from is None) != (year_to is None):
        raise ValueError("Both publication years must be provided together.")
    if year_from is not None:
        for year in (year_from, year_to):
            if isinstance(year, bool) or not isinstance(year, int) or not 1800 <= year <= 2100:
                raise ValueError("Publication years must be whole years between 1800 and 2100.")
        if year_from > year_to:
            raise ValueError("Publication start year must not exceed end year.")
        terms.append(f"({year_from}:{year_to}[dp])")
    filtered = " AND ".join(terms)
    if len(filtered) > 300:
        raise ValueError("Filtered PubMed query exceeds the 300-character limit.")
    return filtered


def search_pubmed(
    query: str,
    *,
    limit: int = 10,
    year_from: int | None = None,
    year_to: int | None = None,
    organism: str | None = None,
    disease: str | None = None,
    compound: str | None = None,
    target: str | None = None,
    http_client=None,
) -> list[dict]:
    pubmed_query = build_pubmed_query(
        query, year_from=year_from, year_to=year_to, organism=organism,
        disease=disease, compound=compound, target=target,
    )
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 20:
        raise ValueError("Literature result limit must be between 1 and 20.")

    settings = get_settings()
    client = http_client or requests
    common = _common_params()
    result = _get_json_response(
        client,
        f"{settings.ncbi_base_url.rstrip('/')}/esearch.fcgi",
        params={**common, "db": "pubmed", "term": pubmed_query, "retmode": "json", "retmax": limit},
        timeout=settings.ncbi_timeout_seconds,
        max_bytes=MAX_NCBI_SEARCH_RESPONSE_BYTES,
        provider="PubMed search",
    ).get("esearchresult")
    ids = result.get("idlist") if isinstance(result, dict) else None
    if (
        not isinstance(ids, list)
        or len(ids) > limit
        or len(ids) != len(set(ids))
        or any(not isinstance(item, str) or not re.fullmatch(r"[0-9]{1,20}", item) for item in ids)
    ):
        raise ValueError("PubMed returned an invalid search response.")
    if not ids:
        return []

    url = f"{settings.ncbi_base_url.rstrip('/')}/efetch.fcgi"
    response = None
    try:
        response = client.get(
            url,
            params={**common, "db": "pubmed", "id": ",".join(ids), "retmode": "xml"},
            timeout=settings.ncbi_timeout_seconds,
            stream=True,
        )
        response.raise_for_status()
        xml_text = _read_limited_response(response, provider="PubMed abstracts", max_bytes=2 * 1024 * 1024)
    except requests.RequestException:
        close = getattr(response, "close", None)
        if callable(close):
            close()
        raise RuntimeError("PubMed abstract retrieval failed.") from None

    xml_text = _strip_official_pubmed_doctype(xml_text)
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        raise ValueError("PubMed returned invalid abstract XML.") from None

    abstracts = {}
    for article in root.findall(".//PubmedArticle"):
        pmid = article.findtext(".//PMID")
        if not pmid or not re.fullmatch(r"[0-9]{1,20}", pmid):
            continue
        parts = []
        for node in article.findall(".//Abstract/AbstractText"):
            text = " ".join("".join(node.itertext()).split())
            label = (node.attrib.get("Label") or node.attrib.get("NlmCategory") or "").strip()
            if text:
                parts.append(f"{label}: {text}" if label else text)
        abstracts[pmid] = "\n".join(parts)[:8000]

    esummary = _get_json_response(
        client,
        f"{settings.ncbi_base_url.rstrip('/')}/esummary.fcgi",
        params={**common, "db": "pubmed", "id": ",".join(ids), "retmode": "json"},
        timeout=settings.ncbi_timeout_seconds,
        max_bytes=4 * 1024 * 1024,
        provider="PubMed summaries",
    ).get("result")
    if not isinstance(esummary, dict):
        raise ValueError("PubMed returned an invalid summary response.")

    records = []
    for pmid in ids:
        item = esummary.get(pmid)
        if not isinstance(item, dict):
            raise ValueError("PubMed returned an incomplete summary response.")
        title = item.get("title")
        pubdate = item.get("pubdate", "")
        if not isinstance(title, str) or len(title) > 1000 or not isinstance(pubdate, str) or len(pubdate) > 100:
            raise ValueError("PubMed returned invalid citation metadata.")
        match = re.search(r"\b(?:19|20)\d{2}\b", pubdate)
        records.append({
            "source_identifier": pmid,
            "title": " ".join(title.split()),
            "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
            "year": int(match.group(0)) if match else None,
            "snippet": abstracts.get(pmid, ""),
            "metadata": {
                "publication_date": pubdate,
                "source": "PubMed",
                "full_text_ingested": False,
                **({"publication_year_filter": [year_from, year_to]} if year_from is not None else {}),
                **({"organism_filter": organism.strip()} if organism is not None else {}),
                **({"disease_filter": disease.strip()} if disease is not None else {}),
                **({"compound_filter": compound.strip()} if compound is not None else {}),
                **({"target_filter": target.strip()} if target is not None else {}),
            },
        })
    return records
