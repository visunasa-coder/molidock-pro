import math

import pytest

from app.services.antigen_conservation import analyze_aligned_protein_fasta
from app.security import create_access_token
from test_api_security import api_client, make_user


ALIGNMENT = ">reference\nA-CDEFG\n>variant_1\nATCNEFG\n>variant_2\nATCNE-G\n"


def test_aligned_protein_conservation_known_reference_values():
    result = analyze_aligned_protein_fasta(ALIGNMENT)
    assert result["sequence_count"] == 3
    assert result["alignment_length"] == 7
    assert result["variable_alignment_positions"] == [2, 4, 6]
    assert result["mean_column_conservation_fraction"] == pytest.approx(20 / 21)
    assert result["columns"][1]["gap_fraction"] == pytest.approx(1 / 3)
    assert result["columns"][3]["residue_counts"] == {"D": 1, "N": 2}
    assert result["columns"][3]["shannon_entropy_bits"] == pytest.approx(0.9182958340544896)
    assert "does not construct an alignment" in result["method"]["input_requirement"]


@pytest.mark.parametrize("fasta", [
    "ACD\n>second\nACD\n",
    ">first\nACD\n>second\nAC\n",
    ">same\nACD\n>same\nACD\n",
    ">first\nACX\n>second\nACD\n",
    ">first\nA--\n>second\nA--\n",
    ">first\nACD\n",
])
def test_aligned_protein_conservation_rejects_invalid_inputs(fasta):
    with pytest.raises(ValueError):
        analyze_aligned_protein_fasta(fasta)


def test_aligned_protein_conservation_rejects_input_over_limit():
    with pytest.raises(ValueError, match="1 MiB"):
        analyze_aligned_protein_fasta(">a\n" + "A" * (1024 * 1024) + "\n>b\n" + "A" * (1024 * 1024))


def test_authenticated_conservation_endpoint_returns_computed_result(api_client):
    client, sessions = api_client
    with sessions() as db:
        user = make_user(db, "vaccine-conservation@example.org")
        user_id = user.id
    payload = {"aligned_fasta": ALIGNMENT}
    assert client.post("/vaccine/sequence/conservation", json_body=payload).status_code == 401
    headers = {"Authorization": f"Bearer {create_access_token(str(user_id))}"}
    response = client.post("/vaccine/sequence/conservation", json_body=payload, headers=headers)
    assert response.status_code == 200, response.json()
    assert response.json()["columns"][3]["shannon_entropy_bits"] == pytest.approx(0.9182958340544896)
    invalid = client.post("/vaccine/sequence/conservation", json_body={"aligned_fasta": ">x\nACD\n>y\nAC"}, headers=headers)
    assert invalid.status_code == 422


def test_conservation_entropy_is_zero_for_conserved_column():
    result = analyze_aligned_protein_fasta(">a\nAAAA\n>b\nAAAA\n")
    assert all(math.isclose(column["shannon_entropy_bits"], 0.0) for column in result["columns"])
