import pytest
from pydantic import ValidationError

from app.schemas_rdplmi import RDPLMIResearchRecord


def valid_record(**overrides):
    payload = {
        "knowledge_system": "IKS",
        "rare_disease_name": "Example rare disease",
        "botanical_name": "Example species",
        "plant_part": "leaf",
        "traditional_preparation": "Documented preparation; details require source verification",
        "knowledge_context": "Context recorded for research provenance, not as a treatment recommendation.",
        "compound_name": "Example compound",
        "pubchem_cid": 123,
        "target_gene_symbol": "EXAMPLE1",
        "target_uniprot_id": "P12345",
        "structure_pdb_id": "1ABC",
        "evidence_type": "traditional_knowledge_documentation",
        "source_title": "Example source title",
        "source_url": "https://example.org/source",
        "source_accession_or_doi": "example-doi",
        "evidence_summary": "This is a source summary requiring verification.",
        "limitations": "No efficacy or clinical benefit is inferred from this record.",
    }
    payload.update(overrides)
    return payload


def test_rdplmi_record_normalizes_pdb_id():
    record = RDPLMIResearchRecord(**valid_record(structure_pdb_id="1abc"))
    assert record.structure_pdb_id == "1ABC"


def test_rdplmi_record_rejects_invalid_pdb_id():
    with pytest.raises(ValidationError):
        RDPLMIResearchRecord(**valid_record(structure_pdb_id="../../"))


def test_rdplmi_record_requires_http_source_url():
    with pytest.raises(ValidationError):
        RDPLMIResearchRecord(**valid_record(source_url="file:///private/source"))


def test_rdplmi_record_requires_explicit_limitations():
    with pytest.raises(ValidationError):
        RDPLMIResearchRecord(**valid_record(limitations="no"))


def test_rdplmi_record_does_not_require_unverified_identifiers():
    payload = valid_record()
    payload["target_gene_symbol"] = ""
    payload["target_uniprot_id"] = ""
    payload["structure_pdb_id"] = ""
    record = RDPLMIResearchRecord(**payload)
    assert record.target_gene_symbol == ""
    assert record.structure_pdb_id == ""
