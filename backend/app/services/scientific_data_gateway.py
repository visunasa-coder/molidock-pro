"""Bounded federated discovery over existing public scientific providers."""

from __future__ import annotations

import json
import re
from typing import Callable

from fastapi import HTTPException
import requests

from app.routers.pubchem import search_compound
from app.routers.protein import search_protein
from app.services.literature import search_pubmed
from app.services.ncbi import NCBIServiceError, search_proteins
from app.services.provider_responses import read_limited_text_response

MAX_QUERY_LENGTH = 200
MAX_PAGE_SIZE = 10
MAX_PAGE = 2
PROVIDERS = {"pubmed", "ncbi_proteins", "ncbi_gene", "clinvar", "rcsb_pdb", "pubchem", "europe_pmc", "crossref", "openalex", "uniprot", "chembl", "chembl_activities", "lotus"}
MAX_PROVIDER_RESPONSE_BYTES = 1024 * 1024


def _provider_json(url: str, params: dict) -> dict:
    try:
        response = requests.get(url, params=params, headers={"User-Agent": "MoliDockPro/1.0 (scientific metadata search)"},
                                timeout=(3, 10), stream=True)
        response.raise_for_status()
        payload = read_limited_text_response(response, max_bytes=MAX_PROVIDER_RESPONSE_BYTES, provider="Scientific metadata provider")
        value = json.loads(payload)
    except (requests.RequestException, json.JSONDecodeError, HTTPException, UnicodeError):
        raise RuntimeError("Scientific metadata provider request failed") from None
    if not isinstance(value, dict):
        raise RuntimeError("Scientific metadata provider returned invalid JSON")
    return value


def _europe_pmc(query: str, page: int, limit: int) -> dict:
    data = _provider_json("https://www.ebi.ac.uk/europepmc/webservices/rest/search", {
        "query": query, "format": "json", "pageSize": page * limit, "page": 1, "resultType": "lite",
    })
    rows = (data.get("resultList") or {}).get("result") or []
    selected = rows[(page - 1) * limit:page * limit]
    records = [{"source_identifier": row.get("pmid") or row.get("id"), "title": row.get("title", ""),
                "url": f"https://europepmc.org/article/MED/{row.get('pmid')}" if row.get("pmid") else f"https://europepmc.org/article/{row.get('source', 'MED')}/{row.get('id', '')}",
                "metadata": {key: row.get(key) for key in ("authorString", "journalTitle", "pubYear", "doi", "isOpenAccess") if row.get(key) is not None}}
               for row in selected]
    hit_count = int(data.get("hitCount") or len(rows))
    return {"provider": "Europe PMC", "provider_url": "https://europepmc.org/RestfulWebService",
            "license_notice": "Search metadata is returned with source identifiers; full-text and abstract reuse depends on the linked record license.",
            "records": records, "record_count": len(records), "has_more": page < MAX_PAGE and hit_count > page * limit}


def _crossref(query: str, page: int, limit: int) -> dict:
    offset = (page - 1) * limit
    data = _provider_json("https://api.crossref.org/works", {"query.bibliographic": query, "rows": limit, "offset": offset})
    message = data.get("message") or {}
    rows = message.get("items") or []
    records = []
    for row in rows:
        doi = row.get("DOI")
        titles = row.get("title") or []
        records.append({"source_identifier": doi or row.get("URL"), "title": titles[0] if titles else "",
                        "url": f"https://doi.org/{doi}" if doi else row.get("URL"),
                        "metadata": {key: row.get(key) for key in ("publisher", "type", "container-title", "published-print", "published-online") if row.get(key) is not None}})
    total = int(message.get("total-results") or 0)
    return {"provider": "Crossref", "provider_url": "https://api.crossref.org/works",
            "license_notice": "Crossref metadata reuse is subject to its current API terms; linked works and abstracts retain their own rights.",
            "records": records, "record_count": len(records), "has_more": page < MAX_PAGE and total > offset + len(records)}


def _openalex(query: str, page: int, limit: int) -> dict:
    data = _provider_json("https://api.openalex.org/works", {"search": query, "per-page": limit, "page": page})
    rows = data.get("results") or []
    records = []
    for row in rows:
        authorships = row.get("authorships") or []
        source = ((authorships[0].get("institutions") or [{}])[0].get("display_name") if authorships else None)
        metadata = {key: row.get(key) for key in ("publication_year", "type", "cited_by_count", "open_access") if row.get(key) is not None}
        if source:
            metadata["first_author_affiliation"] = source
        records.append({"source_identifier": row.get("id"), "title": row.get("title") or "",
                        "url": row.get("doi") or row.get("id"), "metadata": metadata})
    total = int((data.get("meta") or {}).get("count") or 0)
    return {"provider": "OpenAlex", "provider_url": "https://api.openalex.org/works",
            "license_notice": "Bibliographic metadata is sourced from OpenAlex; verify current database terms and the linked work's license before reuse.",
            "records": records, "record_count": len(records), "has_more": page < MAX_PAGE and total > page * limit}


def _uniprot(query: str, page: int, limit: int) -> dict:
    offset = (page - 1) * limit
    data = _provider_json("https://rest.uniprot.org/uniprotkb/search", {
        "query": query, "format": "json", "size": limit, "offset": offset,
        "fields": "accession,protein_name,organism_name,gene_names",
    })
    rows = data.get("results") or []
    records = []
    for row in rows:
        accession = row.get("primaryAccession")
        description = row.get("proteinDescription") or {}
        name = ((description.get("recommendedName") or {}).get("fullName") or {}).get("value")
        if not name:
            alternatives = description.get("submissionNames") or []
            name = (((alternatives[0].get("fullName") or {}).get("value")) if alternatives else None)
        genes = row.get("genes") or []
        gene = ((genes[0].get("geneName") or {}).get("value") if genes else None)
        organism = (row.get("organism") or {}).get("scientificName")
        records.append({"source_identifier": accession, "title": name or accession or "",
                        "organism": organism, "url": f"https://www.uniprot.org/uniprotkb/{accession}" if accession else None,
                        "metadata": {key: value for key, value in {"gene": gene, "organism": organism,
                                                                  "reviewed": row.get("entryType") == "UniProtKB reviewed (Swiss-Prot)"}.items() if value is not None}})
    return {"provider": "UniProtKB", "provider_url": "https://rest.uniprot.org/uniprotkb/search",
            "license_notice": "UniProt record metadata and linked sequence reuse terms must be checked at the source; attribution is required where applicable.",
            "records": records, "record_count": len(records), "has_more": page < MAX_PAGE and len(records) == limit}


def _chembl(query: str, page: int, limit: int) -> dict:
    """Public, bounded ChEMBL molecule search; identity is not activity evidence."""
    data = _provider_json("https://www.ebi.ac.uk/chembl/api/data/molecule/search.json", {
        "q": query, "limit": limit, "offset": (page - 1) * limit,
        "only": "molecule_chembl_id,pref_name,molecule_type,max_phase,first_approval,molecule_structures,molecule_properties",
    })
    rows = data.get("molecules") or []
    records = []
    for row in rows[:limit]:
        identifier = row.get("molecule_chembl_id")
        structures = row.get("molecule_structures") or {}
        properties = row.get("molecule_properties") or {}
        records.append({
            "source_identifier": identifier,
            "title": row.get("pref_name") or identifier or "ChEMBL molecule",
            "url": f"https://www.ebi.ac.uk/chembl/compound_report_card/{identifier}" if identifier else None,
            "metadata": {key: value for key, value in {
                "molecule_type": row.get("molecule_type"), "max_phase": row.get("max_phase"),
                "first_approval": row.get("first_approval"),
                "canonical_smiles": structures.get("canonical_smiles"),
                "standard_inchi_key": structures.get("standard_inchi_key"),
                "molecular_weight": properties.get("mw_freebase"),
                "alogp": properties.get("alogp"),
                "source_kind": "chemical identity record; not natural-occurrence evidence or assay result",
            }.items() if value is not None},
        })
    page_meta = data.get("page_meta") or {}
    total = page_meta.get("total_count")
    has_more = page < MAX_PAGE and (bool(page_meta.get("next")) if "next" in page_meta else (int(total) > page * limit if total is not None else len(rows) == limit))
    return {"provider": "ChEMBL", "provider_url": "https://www.ebi.ac.uk/chembl/api/data/",
            "license_notice": "ChEMBL web services are public; review current ChEMBL terms and source-level attribution before redistribution or commercial reuse.",
            "records": records, "record_count": len(records), "has_more": has_more}


def _chembl_activities(query: str, page: int, limit: int) -> dict:
    """Return bounded experimental activity records with original assay context."""
    if re.fullmatch(r"CHEMBL[0-9]+", query.upper()):
        molecule_ids = [query.upper()]
    else:
        molecules = _chembl(query, 1, min(3, limit))
        molecule_ids = [str(row["source_identifier"]) for row in molecules["records"] if row.get("source_identifier")]
    if not molecule_ids:
        return {"provider": "ChEMBL Activity", "provider_url": "https://www.ebi.ac.uk/chembl/api/data/activity/",
                "license_notice": "No ChEMBL molecule identity was resolved; no assay result is inferred.",
                "records": [], "record_count": 0, "has_more": False}
    data = _provider_json("https://www.ebi.ac.uk/chembl/api/data/activity.json", {
        "molecule_chembl_id__in": ",".join(molecule_ids), "limit": limit, "offset": (page - 1) * limit,
        "only": "activity_id,molecule_chembl_id,target_chembl_id,assay_chembl_id,assay_type,assay_description,target_organism,standard_type,standard_relation,standard_value,standard_units,pchembl_value,data_validity_comment,document_chembl_id",
    })
    rows = data.get("activities") or []
    records = []
    for row in rows[:limit]:
        identifier = row.get("activity_id")
        metadata = {key: row.get(key) for key in (
            "molecule_chembl_id", "target_chembl_id", "assay_chembl_id", "assay_type",
            "assay_description", "target_organism", "standard_type", "standard_relation",
            "standard_value", "standard_units", "pchembl_value", "data_validity_comment",
            "document_chembl_id",
        ) if row.get(key) is not None}
        metadata["evidence_class"] = "provider-reported experimental assay record; endpoint and assay context are retained"
        records.append({"source_identifier": str(identifier) if identifier is not None else None,
                        "title": f"{row.get('standard_type') or 'Activity'} · {row.get('molecule_chembl_id') or 'ChEMBL molecule'}",
                        "url": f"https://www.ebi.ac.uk/chembl/inspect/activity/{identifier}" if identifier is not None else "https://www.ebi.ac.uk/chembl/",
                        "metadata": metadata})
    page_meta = data.get("page_meta") or {}
    total = page_meta.get("total_count")
    has_more = page < MAX_PAGE and (bool(page_meta.get("next")) if "next" in page_meta else (int(total) > page * limit if total is not None else len(rows) == limit))
    return {"provider": "ChEMBL Activity", "provider_url": "https://www.ebi.ac.uk/chembl/api/data/activity/",
            "license_notice": "Values retain ChEMBL assay and document identifiers. Review current ChEMBL and source-level terms before reuse; measurements from different assay contexts are not interchangeable.",
            "records": records, "record_count": len(records), "has_more": has_more}


def _lotus(query: str, page: int, limit: int) -> dict:
    """LOTUS simple search for natural-product records and reported occurrence context."""
    if page > 1:
        return {"provider": "LOTUS", "provider_url": "https://lotus.naturalproducts.net/",
                "license_notice": "LOTUS records are sourced from its documented API; review current source attribution and license details.",
                "records": [], "record_count": 0, "has_more": False, "state": "pagination_not_documented"}
    data = _provider_json("https://lotus.naturalproducts.net/api/search/simple", {"query": query})
    rows = data.get("naturalProducts") or []
    if not isinstance(rows, list):
        raise RuntimeError("LOTUS returned an invalid naturalProducts collection")
    records = []
    for row in rows[:limit]:
        if not isinstance(row, dict):
            continue
        identifier = row.get("lotus_id") or row.get("id") or row.get("identifier")
        name = row.get("traditional_name") or row.get("name") or row.get("title") or identifier or "LOTUS natural-product record"
        metadata = {key: row.get(key) for key in (
            "inchikey", "inchi", "smiles", "canonical_smiles", "molecular_formula", "molecular_weight",
            "organism", "organisms", "taxon", "references", "doi",
        ) if row.get(key) is not None}
        metadata["record_interpretation"] = "LOTUS natural-product result; inspect linked organism and literature fields for occurrence evidence"
        records.append({"source_identifier": identifier, "title": name,
                        "url": f"https://lotus.naturalproducts.net/compound/{identifier}" if identifier else "https://lotus.naturalproducts.net/",
                        "metadata": metadata})
    return {"provider": "LOTUS", "provider_url": "https://lotus.naturalproducts.net/documentation",
            "license_notice": "LOTUS occurrence records and linked source evidence retain their own provenance; LOTUS documents open-data availability, but verify the current release and record-level terms before reuse.",
            "records": records, "record_count": len(records), "has_more": False,
            "additional_matches_truncated": len(rows) > limit,
            "pagination_state": "simple-search API does not document pagination; results are locally capped after bounded response parsing"}


def _validate_query(query: str) -> str:
    if not isinstance(query, str) or not query.strip() or len(query.strip()) > MAX_QUERY_LENGTH:
        raise ValueError("Query must contain 1 to 200 characters.")
    clean = " ".join(query.split())
    if len(clean) >= 40 and re.fullmatch(r"[ACGTUNRYKMSWBDHVXacgtunrykmswbdhvx]+", clean):
        raise ValueError("Sequence-like inputs are not sent to online providers. Use a local sequence-analysis workflow.")
    if len(clean) >= 40 and re.fullmatch(r"[ACDEFGHIKLMNPQRSTVWYBXZJUO*acdefghiklmnpqrstvwybxzjuo*]+", clean):
        raise ValueError("Sequence-like inputs are not sent to online providers. Use a local sequence-analysis workflow.")
    return clean


def _pubmed(query: str, page: int, limit: int) -> dict:
    fetch_limit = page * limit
    rows = search_pubmed(query, limit=fetch_limit)
    records = rows[(page - 1) * limit:page * limit]
    return {
        "provider": "PubMed / NCBI",
        "provider_url": "https://pubmed.ncbi.nlm.nih.gov/",
        "license_notice": "Bibliographic metadata and abstracts are provided by NLM/NCBI; article rights vary by publisher.",
        "records": records,
        "has_more": len(rows) == fetch_limit and page < MAX_PAGE,
        "record_count": len(records),
    }


def _ncbi_proteins(query: str, page: int, limit: int) -> dict:
    rows = search_proteins(query, limit=page * limit)
    records = rows[(page - 1) * limit:page * limit]
    mapped = [{
        "source_identifier": row.get("accession_version") or row.get("accession"),
        "title": row.get("title", ""),
        "organism": row.get("organism", ""),
        "url": f"https://www.ncbi.nlm.nih.gov/protein/{row.get('accession_version') or row.get('accession')}",
        "metadata": row,
    } for row in records]
    return {
        "provider": "NCBI Protein",
        "provider_url": "https://www.ncbi.nlm.nih.gov/protein/",
        "license_notice": "NCBI data reuse and attribution conditions apply; verify record-level source terms.",
        "records": mapped,
        "has_more": len(rows) == page * limit and page < MAX_PAGE,
        "record_count": len(mapped),
    }


def _ncbi_genes(query: str, page: int, limit: int) -> dict:
    from app.config import get_settings

    settings = get_settings()
    shared = {"tool": settings.ncbi_tool}
    if settings.ncbi_email:
        shared["email"] = settings.ncbi_email
    if settings.ncbi_api_key:
        shared["api_key"] = settings.ncbi_api_key
    offset = (page - 1) * limit
    search = _provider_json("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi", {
        **shared, "db": "gene", "term": query, "retmode": "json", "retstart": offset, "retmax": limit,
    })
    search_result = search.get("esearchresult") or {}
    identifiers = search_result.get("idlist") or []
    try:
        count = int(search_result.get("count") or 0)
    except (TypeError, ValueError):
        raise RuntimeError("NCBI Gene returned invalid result counts") from None
    summaries = {}
    if identifiers:
        summary = _provider_json("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi", {
            **shared, "db": "gene", "id": ",".join(identifiers), "retmode": "json",
        })
        summaries = summary.get("result") or {}
    records = []
    for identifier in identifiers[:limit]:
        row = summaries.get(identifier) or {}
        if not row:
            continue
        records.append({
            "source_identifier": str(identifier),
            "title": row.get("name") or row.get("description") or f"NCBI Gene {identifier}",
            "organism": row.get("organism", {}).get("scientificname") if isinstance(row.get("organism"), dict) else None,
            "url": f"https://www.ncbi.nlm.nih.gov/gene/{identifier}",
            "metadata": {key: row.get(key) for key in ("description", "name", "nomenclaturesymbol", "chromosome", "maplocation", "geneticsource") if row.get(key) is not None},
        })
    return {
        "provider": "NCBI Gene", "provider_url": "https://www.ncbi.nlm.nih.gov/gene/",
        "license_notice": "NCBI data reuse and attribution conditions apply; check linked record sources and current NCBI terms before redistribution or commercial reuse.",
        "records": records, "record_count": len(records), "has_more": count > offset + limit and page < MAX_PAGE,
    }


def _clinvar(query: str, page: int, limit: int) -> dict:
    from app.config import get_settings

    settings = get_settings()
    shared = {"tool": settings.ncbi_tool}
    if settings.ncbi_email:
        shared["email"] = settings.ncbi_email
    if settings.ncbi_api_key:
        shared["api_key"] = settings.ncbi_api_key
    offset = (page - 1) * limit
    search = _provider_json("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi", {
        **shared, "db": "clinvar", "term": query, "retmode": "json", "retstart": offset, "retmax": limit,
    })
    result = search.get("esearchresult") or {}
    identifiers = result.get("idlist") or []
    try:
        count = int(result.get("count") or 0)
    except (TypeError, ValueError):
        raise RuntimeError("NCBI ClinVar returned invalid result counts") from None
    summaries = {}
    if identifiers:
        payload = _provider_json("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi", {
            **shared, "db": "clinvar", "id": ",".join(identifiers), "retmode": "json",
        })
        summaries = payload.get("result") or {}
    records = []
    for identifier in identifiers[:limit]:
        row = summaries.get(identifier) or {}
        if not isinstance(row, dict) or str(row.get("uid")) != str(identifier):
            continue
        records.append({
            "source_identifier": str(identifier), "title": row.get("title") or f"ClinVar record {identifier}",
            "url": f"https://www.ncbi.nlm.nih.gov/clinvar/variation/{identifier}/",
            "metadata": {key: row.get(key) for key in ("accession", "clinical_significance", "review_status", "variation_set", "genes") if row.get(key) is not None},
        })
    return {
        "provider": "NCBI ClinVar", "provider_url": "https://www.ncbi.nlm.nih.gov/clinvar/",
        "license_notice": "ClinVar assertions and source submissions have record-level review status and provenance; verify current NCBI and submitter terms before reuse. This search is not a clinical interpretation.",
        "records": records, "record_count": len(records), "has_more": count > offset + limit and page < MAX_PAGE,
    }


def _rcsb(query: str, page: int, limit: int) -> dict:
    if page > 1:
        return {"provider": "RCSB PDB", "provider_url": "https://www.rcsb.org/", "license_notice": "RCSB PDB data usage terms apply; verify entry-level attribution.", "records": [], "has_more": False, "record_count": 0, "state": "page_not_supported_by_adapter"}
    payload = search_protein(query)
    rows = payload.get("result_set", []) if isinstance(payload, dict) else []
    records = [{
        "source_identifier": row.get("identifier"),
        "title": row.get("identifier"),
        "url": f"https://www.rcsb.org/structure/{row.get('identifier')}",
        "metadata": {"score": row.get("score")},
    } for row in rows[:limit]]
    return {"provider": "RCSB PDB", "provider_url": "https://www.rcsb.org/", "license_notice": "RCSB PDB data usage terms apply; verify entry-level attribution.", "records": records, "has_more": False, "record_count": len(records)}


def target_protein_structure_search(gene_symbol: str, target_name: str) -> dict:
    """Bounded UniProt gene mapping and RCSB structure-candidate search."""
    if not isinstance(gene_symbol, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]{0,29}", gene_symbol.strip()):
        raise ValueError("A validated target gene symbol is required for protein mapping.")
    gene = gene_symbol.strip()
    name = " ".join(target_name.split())[:200] if isinstance(target_name, str) else ""
    rcsb_query = " ".join(part for part in (name, gene, "Homo sapiens") if part)
    attempts = {
        "uniprot": lambda: _uniprot(f"gene_exact:{gene} AND organism_id:9606", 1, 10),
        "rcsb_pdb": lambda: _rcsb(rcsb_query, 1, 10),
    }
    results = {}
    for provider, retrieve in attempts.items():
        try:
            results[provider] = {"state": "ok", **retrieve()}
        except Exception:
            results[provider] = {"provider": provider, "state": "unavailable", "records": [], "record_count": 0,
                                 "error": "Provider request failed or returned invalid data."}
    return {
        "gene_symbol": gene,
        "queries": {"uniprot": f"gene_exact:{gene} AND organism_id:9606", "rcsb_pdb": rcsb_query},
        "providers": results,
        "limitations": "UniProt entries and RCSB hits are mapping/structure candidates requiring researcher review. RCSB entry presence does not prove the entry contains the intended target chain; verify chain mapping, mutation state, construct and structure quality before preparation.",
    }


def _pubchem(query: str, page: int, _limit: int) -> dict:
    if page > 1:
        return {"provider": "PubChem", "provider_url": "https://pubchem.ncbi.nlm.nih.gov/", "license_notice": "Contributed data may have source-specific terms; check record provenance.", "records": [], "has_more": False, "record_count": 0, "state": "single_identity_lookup"}
    try:
        row = search_compound(query)
    except HTTPException as exc:
        if exc.status_code == 404:
            row = None
        else:
            raise RuntimeError("PubChem adapter request failed.") from None
    records = [] if row is None else [{
        "source_identifier": str(row.get("cid")),
        "title": row.get("iupac_name") or query,
        "url": row.get("source_url"),
        "metadata": row,
    }]
    return {"provider": "PubChem", "provider_url": "https://pubchem.ncbi.nlm.nih.gov/", "license_notice": "Contributed data may have source-specific terms; check record provenance.", "records": records, "has_more": False, "record_count": len(records)}


ADAPTERS: dict[str, Callable[[str, int, int], dict]] = {
    "pubmed": _pubmed,
    "ncbi_proteins": _ncbi_proteins,
    "ncbi_gene": _ncbi_genes,
    "clinvar": _clinvar,
    "rcsb_pdb": _rcsb,
    "pubchem": _pubchem,
    "europe_pmc": _europe_pmc,
    "crossref": _crossref,
    "openalex": _openalex,
    "uniprot": _uniprot,
    "chembl": _chembl,
    "chembl_activities": _chembl_activities,
    "lotus": _lotus,
}


def federated_search(query: str, *, providers: list[str] | None = None, page: int = 1, limit: int = 10) -> dict:
    clean = _validate_query(query)
    if isinstance(page, bool) or not 1 <= page <= MAX_PAGE:
        raise ValueError(f"Page must be between 1 and {MAX_PAGE}; provider adapters currently support at most two bounded pages.")
    if isinstance(limit, bool) or not 1 <= limit <= MAX_PAGE_SIZE:
        raise ValueError(f"Page size must be between 1 and {MAX_PAGE_SIZE}.")
    selected = providers or ["pubmed", "ncbi_proteins", "rcsb_pdb", "pubchem"]
    if not selected or len(selected) > len(PROVIDERS) or len(set(selected)) != len(selected) or any(item not in PROVIDERS for item in selected):
        raise ValueError("Select one or more supported providers: pubmed, ncbi_proteins, ncbi_gene, clinvar, rcsb_pdb, pubchem, europe_pmc, crossref, openalex, uniprot, chembl, chembl_activities, lotus.")

    results = {}
    for provider_id in selected:
        try:
            results[provider_id] = {"state": "ok", **ADAPTERS[provider_id](clean, page, limit)}
        except (RuntimeError, ValueError, NCBIServiceError, HTTPException):
            results[provider_id] = {
                "provider": provider_id,
                "state": "unavailable",
                "record_count": 0,
                "records": [],
                "error": "Provider search failed or returned invalid data; retry later.",
            }
    return {
        "query": clean,
        "page": page,
        "page_size": limit,
        "providers": results,
        "retrieval_policy": "Search returns bounded metadata only. Download or record retrieval is an explicit provider-specific action.",
        "private_sequence_policy": "Sequence-like queries are rejected and are not transmitted to external providers.",
    }


def automatic_compatible_search(
    query: str, *, operation: str, preferred_provider: str = "pubmed", page: int = 1, limit: int = 10,
) -> dict:
    """Use a bounded same-domain literature fallback while preserving source identity.

    Search corpora are complementary, not record-equivalent. The selected source
    and every failed/empty attempt are returned so callers never treat a fallback
    record as an identical replacement for another provider's record.
    """
    clean = _validate_query(query)
    if isinstance(page, bool) or not 1 <= page <= MAX_PAGE:
        raise ValueError(f"Page must be between 1 and {MAX_PAGE}.")
    if isinstance(limit, bool) or not 1 <= limit <= MAX_PAGE_SIZE:
        raise ValueError(f"Page size must be between 1 and {MAX_PAGE_SIZE}.")
    if operation != "literature_search":
        raise ValueError("Automatic fallback is currently supported only for literature metadata search.")
    chain = ["pubmed", "europe_pmc", "crossref", "openalex"]
    if preferred_provider not in chain:
        raise ValueError("Preferred literature provider must be PubMed, Europe PMC, Crossref, or OpenAlex.")
    ordered = [preferred_provider, *(provider for provider in chain if provider != preferred_provider)]
    attempts = []
    for provider_id in ordered:
        try:
            result = ADAPTERS[provider_id](clean, page, limit)
            records = result.get("records") if isinstance(result, dict) else None
            if not isinstance(records, list):
                attempts.append({"provider_id": provider_id, "state": "invalid_response"})
                continue
            if not records:
                attempts.append({"provider_id": provider_id, "state": "no_records"})
                continue
            attempts.append({"provider_id": provider_id, "state": "selected", "record_count": len(records)})
            return {
                "query": clean,
                "operation": operation,
                "status": "records_found",
                "selected_provider_id": provider_id,
                "fallback_used": provider_id != preferred_provider,
                "provider_result": {"state": "ok", **result},
                "attempts": attempts,
                "compatibility_note": "All choices are scholarly literature metadata searches. Provider coverage differs; record identities are not assumed equivalent and each result retains its source identifier and URL.",
            }
        except (RuntimeError, ValueError, NCBIServiceError, HTTPException):
            attempts.append({"provider_id": provider_id, "state": "unavailable"})
    return {
        "query": clean,
        "operation": operation,
        "status": "no_compatible_records",
        "selected_provider_id": None,
        "fallback_used": False,
        "provider_result": None,
        "attempts": attempts,
        "compatibility_note": "No literature provider returned records. No non-literature evidence source was substituted.",
    }
