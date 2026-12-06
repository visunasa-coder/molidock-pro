import pytest
from fastapi import HTTPException

from app.routers.vaccine import (
    clean_protein_sequence,
    fetch_antigen_source,
    parse_hla_alleles,
    plan_vaccine_construct,
    validate_protein_sequence,
)
from app.services.ncbi import NCBISequenceTooLongError


def test_clean_protein_sequence_removes_fasta_header():
    assert clean_protein_sequence(">antigen\nACD EFG\nHIK") == "ACDEFGHIK"


def test_clean_protein_sequence_rejects_multiple_fasta_records():
    with pytest.raises(ValueError, match="one protein FASTA record"):
        clean_protein_sequence(">antigen-one\nACDEFGHIK\n>antigen-two\nLMNPQRSTV")


def test_validate_protein_sequence_returns_client_error_for_multiple_records():
    with pytest.raises(HTTPException) as error:
        validate_protein_sequence(">one\nACDEFGHIK\n>two\nLMNPQRSTV", min_length=9)
    assert error.value.status_code == 400
    assert "one protein FASTA record" in error.value.detail


def test_fetch_antigen_source_returns_payload_too_large_for_overlength_record(monkeypatch):
    def overlength(_accession):
        raise NCBISequenceTooLongError("NCBI protein sequence exceeds the configured 5-amino-acid limit.")

    monkeypatch.setattr("app.routers.vaccine.fetch_protein_fasta", overlength)

    with pytest.raises(HTTPException) as error:
        fetch_antigen_source("NP_123", user=object())

    assert error.value.status_code == 413


@pytest.mark.parametrize("fasta", ["ACDEFGHIK\n>antigen\nLMNPQRSTV", ">\nACDEFGHIK"])
def test_clean_protein_sequence_rejects_malformed_fasta_records(fasta):
    with pytest.raises(ValueError):
        clean_protein_sequence(fasta)


def test_plan_vaccine_construct_returns_windows_and_gates():
    result = plan_vaccine_construct(
        project_name="Spike candidate",
        construct_type="mhc-i",
        fasta=">spike\nACDEFGHIKLMNPQRSTVWYACDEFGHIK",
        user=object(),
    )

    assert result["projectName"] == "Spike candidate"
    assert result["constructType"] == "mhc-i"
    assert result["length"] == 29
    assert result["windows"][0]["sequence"] == "ACDEFGHIK"
    assert "Sequence QC" in result["requiredGates"]


def test_plan_vaccine_construct_rejects_unknown_construct_type():
    with pytest.raises(HTTPException) as error:
        plan_vaccine_construct(
            project_name="Candidate",
            construct_type="unsupported",
            fasta=">target\nACDEFGHIKLMNPQRSTVWY",
            user=object(),
        )
    assert error.value.status_code == 400
    assert "Unsupported construct type" in error.value.detail


def test_parse_hla_alleles_deduplicates_human_alleles():
    assert parse_hla_alleles(
        "HLA-A*02:01, HLA-A*01:01\nHLA-A*02:01",
        mhc_class="mhc-i",
    ) == ["HLA-A*02:01", "HLA-A*01:01"]


def test_parse_hla_alleles_rejects_invalid_format():
    with pytest.raises(HTTPException, match="Invalid human HLA allele format"):
        parse_hla_alleles("A2", mhc_class="mhc-i")
