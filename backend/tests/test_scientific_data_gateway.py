import pytest

from app.services import scientific_data_gateway as gateway


def test_federated_search_returns_provider_attribution_and_isolates_failures(monkeypatch) -> None:
    monkeypatch.setitem(gateway.ADAPTERS, "pubmed", lambda query, page, limit: {
        "provider": "PubMed / NCBI", "provider_url": "https://pubmed.ncbi.nlm.nih.gov/",
        "license_notice": "Record terms apply.", "records": [{"source_identifier": "123"}],
        "record_count": 1, "has_more": False,
    })
    monkeypatch.setitem(gateway.ADAPTERS, "pubchem", lambda *_args: (_ for _ in ()).throw(RuntimeError("provider offline")))

    result = gateway.federated_search("aspirin", providers=["pubmed", "pubchem"], page=1, limit=5)

    assert result["providers"]["pubmed"]["records"][0]["source_identifier"] == "123"
    assert result["providers"]["pubchem"]["state"] == "unavailable"
    assert result["providers"]["pubchem"]["records"] == []
    assert "explicit provider-specific action" in result["retrieval_policy"]


def test_automatic_literature_fallback_preserves_selected_provider_and_attempts(monkeypatch) -> None:
    monkeypatch.setitem(gateway.ADAPTERS, "pubmed", lambda *_args: (_ for _ in ()).throw(RuntimeError("offline")))
    monkeypatch.setitem(gateway.ADAPTERS, "europe_pmc", lambda *_args: {
        "provider": "Europe PMC", "provider_url": "https://europepmc.org/",
        "records": [{"source_identifier": "MED:987", "url": "https://europepmc.org/article/MED/987"}],
        "record_count": 1,
    })
    result = gateway.automatic_compatible_search("dystrophin", operation="literature_search", limit=5)
    assert result["status"] == "records_found"
    assert result["selected_provider_id"] == "europe_pmc"
    assert result["fallback_used"] is True
    assert result["attempts"] == [
        {"provider_id": "pubmed", "state": "unavailable"},
        {"provider_id": "europe_pmc", "state": "selected", "record_count": 1},
    ]
    assert result["provider_result"]["provider"] == "Europe PMC"
    assert result["provider_result"]["records"][0]["source_identifier"] == "MED:987"
    assert "not assumed equivalent" in result["compatibility_note"]


def test_automatic_literature_fallback_stops_on_preferred_results(monkeypatch) -> None:
    calls = []
    monkeypatch.setitem(gateway.ADAPTERS, "pubmed", lambda *_args: (
        calls.append("pubmed") or {"provider": "PubMed", "records": [{"source_identifier": "PMID:1"}], "record_count": 1}
    ))
    monkeypatch.setitem(gateway.ADAPTERS, "europe_pmc", lambda *_args: calls.append("europe_pmc"))
    result = gateway.automatic_compatible_search("dystrophin", operation="literature_search")
    assert result["selected_provider_id"] == "pubmed"
    assert result["fallback_used"] is False
    assert calls == ["pubmed"]


def test_automatic_literature_fallback_reports_no_compatible_records(monkeypatch) -> None:
    for provider in ("pubmed", "europe_pmc", "crossref", "openalex"):
        monkeypatch.setitem(gateway.ADAPTERS, provider, lambda *_args: {"records": [], "record_count": 0})
    result = gateway.automatic_compatible_search("rare disease", operation="literature_search")
    assert result["status"] == "no_compatible_records"
    assert result["selected_provider_id"] is None
    assert [item["state"] for item in result["attempts"]] == ["no_records"] * 4


def test_automatic_fallback_rejects_unsupported_scientific_operation() -> None:
    with pytest.raises(ValueError, match="only for literature"):
        gateway.automatic_compatible_search("aspirin", operation="chemical_identity")


def test_rdplmi_target_mapping_uses_bounded_provider_queries_and_keeps_sources_separate(monkeypatch) -> None:
    calls = []
    monkeypatch.setattr(gateway, "_uniprot", lambda query, page, limit: (
        calls.append(("uniprot", query, page, limit)) or {
            "provider": "UniProtKB", "records": [{"source_identifier": "P00001", "title": "Example protein"}], "record_count": 1,
        }
    ))
    monkeypatch.setattr(gateway, "_rcsb", lambda query, page, limit: (
        calls.append(("rcsb_pdb", query, page, limit)) or {
            "provider": "RCSB PDB", "records": [{"source_identifier": "1ABC", "title": "1ABC"}], "record_count": 1,
        }
    ))
    result = gateway.target_protein_structure_search("DMD", "dystrophin")
    assert [call[0] for call in calls] == ["uniprot", "rcsb_pdb"]
    assert all(call[2:] == (1, 10) for call in calls)
    assert "gene_exact:DMD" in result["queries"]["uniprot"]
    assert result["providers"]["uniprot"]["records"][0]["source_identifier"] == "P00001"
    assert result["providers"]["rcsb_pdb"]["records"][0]["source_identifier"] == "1ABC"
    assert "does not prove the entry contains" in result["limitations"]


def test_rdplmi_target_mapping_rejects_unsafe_gene_symbols_and_isolates_provider_failure(monkeypatch) -> None:
    with pytest.raises(ValueError):
        gateway.target_protein_structure_search('DMD" OR *', "dystrophin")
    monkeypatch.setattr(gateway, "_uniprot", lambda *_args: (_ for _ in ()).throw(RuntimeError("offline")))
    monkeypatch.setattr(gateway, "_rcsb", lambda *_args: {"provider": "RCSB PDB", "records": [], "record_count": 0})
    result = gateway.target_protein_structure_search("DMD", "dystrophin")
    assert result["providers"]["uniprot"]["state"] == "unavailable"
    assert result["providers"]["rcsb_pdb"]["state"] == "ok"


@pytest.mark.parametrize("query", ["A" * 40, "\n  ", "x" * 201])
def test_gateway_rejects_sequences_blank_and_oversized_queries(query: str) -> None:
    with pytest.raises(ValueError):
        gateway.federated_search(query)


def test_gateway_bounds_page_size_and_provider_selection() -> None:
    with pytest.raises(ValueError):
        gateway.federated_search("target", page=3)
    with pytest.raises(ValueError):
        gateway.federated_search("target", providers=["pubmed", "pubmed"])

@pytest.mark.parametrize("provider,fixture", [
    ("europe_pmc", {"hitCount": 12, "resultList": {"result": [{"id": str(i), "title": f"Paper {i}", "source": "MED"} for i in range(8)]}}),
    ("crossref", {"message": {"total-results": 12, "items": [{"DOI": f"10.1/{i}", "title": [f"Paper {i}"]} for i in range(4, 8)]}}),
    ("openalex", {"meta": {"count": 12}, "results": [{"id": f"https://openalex.org/W{i}", "title": f"Paper {i}"} for i in range(4, 8)]}),
])
def test_additional_official_metadata_adapters_are_bounded_and_attributed(monkeypatch, provider, fixture):
    monkeypatch.setattr(gateway, "_provider_json", lambda url, params: fixture)
    result = gateway.federated_search("drug target", providers=[provider], page=1, limit=4)
    record = result["providers"][provider]
    assert record["state"] == "ok"
    assert record["record_count"] == 4
    assert record["records"][0]["source_identifier"]
    assert record["license_notice"]
    assert record["has_more"] is True


def test_uniprot_search_adapter_maps_accession_gene_and_organism(monkeypatch):
    fixture = {"results": [{
        "primaryAccession": f"P{i:05d}",
        "proteinDescription": {"recommendedName": {"fullName": {"value": f"Protein {i}"}}},
        "genes": [{"geneName": {"value": f"GENE{i}"}}],
        "organism": {"scientificName": "Homo sapiens"},
        "entryType": "UniProtKB reviewed (Swiss-Prot)",
    } for i in range(4)]}
    observed = {}
    def provider_json(url, params):
        observed.update(url=url, params=params)
        return fixture
    monkeypatch.setattr(gateway, "_provider_json", provider_json)
    record = gateway.federated_search("kinase", providers=["uniprot"], page=1, limit=4)["providers"]["uniprot"]
    assert observed["params"]["offset"] == 0
    assert record["records"][0]["source_identifier"] == "P00000"
    assert record["records"][0]["metadata"]["gene"] == "GENE0"
    assert record["records"][0]["organism"] == "Homo sapiens"
    assert record["license_notice"] and record["has_more"] is True


def test_chembl_adapter_selects_bounded_chemical_metadata_without_activity_claim(monkeypatch):
    observed = {}
    monkeypatch.setattr(gateway, "_provider_json", lambda url, params: observed.update(url=url, params=params) or {
        "page_meta": {"limit": 5, "offset": 0, "next": "/next", "total_count": 21},
        "molecules": [{"molecule_chembl_id": "CHEMBL25", "pref_name": "Aspirin", "molecule_type": "Small molecule",
                       "molecule_structures": {"canonical_smiles": "CC(=O)Oc1ccccc1C(=O)O"},
                       "molecule_properties": {"mw_freebase": "180.16"}}],
    })
    record = gateway.federated_search("aspirin", providers=["chembl"], page=1, limit=5)["providers"]["chembl"]
    assert record["records"][0]["source_identifier"] == "CHEMBL25"
    assert record["records"][0]["metadata"]["molecular_weight"] == "180.16"
    assert "not natural-occurrence evidence" in record["records"][0]["metadata"]["source_kind"]
    assert observed["params"]["limit"] == 5 and observed["params"]["offset"] == 0
    assert record["has_more"] is True


def test_chembl_activity_adapter_keeps_assay_context_and_measurement_units(monkeypatch):
    observed = {}
    monkeypatch.setattr(gateway, "_chembl", lambda *_args: {"records": [{"source_identifier": "CHEMBL25"}]})
    monkeypatch.setattr(gateway, "_provider_json", lambda url, params: observed.update(url=url, params=params) or {
        "page_meta": {"limit": 1, "offset": 0, "next": "/next", "total_count": 7},
        "activities": [{"activity_id": 9901, "molecule_chembl_id": "CHEMBL25", "target_chembl_id": "CHEMBL240",
                        "assay_chembl_id": "CHEMBL9001", "assay_type": "B", "assay_description": "Example binding assay",
                        "target_organism": "Homo sapiens", "standard_type": "IC50", "standard_relation": "=",
                        "standard_value": "120", "standard_units": "nM", "pchembl_value": "6.92",
                        "document_chembl_id": "CHEMBL113"}],
    })
    record = gateway.federated_search("aspirin", providers=["chembl_activities"], limit=1)["providers"]["chembl_activities"]
    metadata = record["records"][0]["metadata"]
    assert observed["url"].endswith("/activity.json")
    assert observed["params"]["molecule_chembl_id__in"] == "CHEMBL25"
    assert metadata["standard_type"] == "IC50"
    assert metadata["standard_value"] == "120" and metadata["standard_units"] == "nM"
    assert metadata["assay_chembl_id"] == "CHEMBL9001"
    assert metadata["evidence_class"].startswith("provider-reported experimental")
    assert record["has_more"] is True


def test_lotus_adapter_preserves_natural_product_source_context_and_bounds_rows(monkeypatch):
    observed = {}
    monkeypatch.setattr(gateway, "_provider_json", lambda url, params: observed.update(url=url, params=params) or {
        "naturalProducts": [
            {"lotus_id": "LTS0253154", "traditional_name": "Example", "organism": "Plant example", "doi": "10.1/example"},
            {"lotus_id": "LTS0253155", "traditional_name": "Second"},
        ],
    })
    result = gateway.federated_search("LTS0253154", providers=["lotus"], limit=1)["providers"]["lotus"]
    assert observed["url"].endswith("/api/search/simple")
    assert result["record_count"] == 1
    assert result["records"][0]["source_identifier"] == "LTS0253154"
    assert result["records"][0]["metadata"]["organism"] == "Plant example"
    assert "occurrence evidence" in result["records"][0]["metadata"]["record_interpretation"]
    assert result["has_more"] is False
    assert result["additional_matches_truncated"] is True


def test_ncbi_gene_adapter_paginates_ids_and_fetches_only_selected_summaries(monkeypatch):
    requests = []
    def provider_json(url, params):
        requests.append((url, params))
        if "esearch" in url:
            return {"esearchresult": {"count": "5", "idlist": ["42", "43"]}}
        return {"result": {
            "42": {"name": "GENE42", "description": "Example gene", "organism": {"scientificname": "Homo sapiens"}},
            "43": {"name": "GENE43", "chromosome": "7"},
        }}

    monkeypatch.setattr(gateway, "_provider_json", provider_json)
    result = gateway.federated_search("example gene", providers=["ncbi_gene"], page=2, limit=2)["providers"]["ncbi_gene"]

    assert len(requests) == 2
    assert requests[0][1]["retstart"] == 2
    assert requests[1][1]["id"] == "42,43"
    assert result["records"][0]["title"] == "GENE42"
    assert result["records"][0]["organism"] == "Homo sapiens"
    assert result["has_more"] is False
    assert result["license_notice"]


def test_clinvar_adapter_fetches_only_selected_bounded_summaries(monkeypatch):
    requests = []

    def provider_json(url, params):
        requests.append((url, params))
        if params["db"] != "clinvar":
            raise AssertionError("ClinVar adapter used the wrong NCBI database")
        if url.endswith("esearch.fcgi"):
            return {"esearchresult": {"count": "13", "idlist": ["101", "102"]}}
        return {"result": {"101": {"uid": "101", "title": "Variant A", "accession": "VCV000000101"}, "102": {"uid": "102", "title": "Variant B"}}}

    monkeypatch.setattr(gateway, "_provider_json", provider_json)
    result = gateway.federated_search("BRCA1 variant", providers=["clinvar"], page=2, limit=2)["providers"]["clinvar"]
    assert result["record_count"] == 2
    assert result["records"][0]["source_identifier"] == "101"
    assert result["records"][0]["metadata"]["accession"] == "VCV000000101"
    assert result["has_more"] is False  # adapter intentionally caps pages at two
    assert requests[0][1]["retstart"] == 2
    assert requests[1][1]["id"] == "101,102"
