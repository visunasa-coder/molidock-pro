"""In-process authenticated API acceptance for processed differential analysis."""

import pytest
import shutil

from test_api_security import api_client, make_user
from app.security import create_access_token


def test_differential_endpoint_requires_auth_and_returns_computed_result(api_client):
    client, sessions = api_client
    with sessions() as db:
        user = make_user(db, "differential-researcher@example.org")
        user_id = user.id
    payload = {
        "sample_ids": ["A1", "A2", "A3", "B1", "B2", "B3"],
        "group_labels": ["control", "control", "control", "treated", "treated", "treated"],
        "feature_ids": ["feature-1"],
        "values": [[1], [2], [3], [4], [5], [6]],
    }
    denied = client.post("/chemistry/omics/differential", json_body=payload)
    assert denied.status_code == 401

    token = create_access_token(str(user_id))
    accepted = client.post(
        "/chemistry/omics/differential",
        json_body=payload,
        headers={"Authorization": f"Bearer {token}"},
    )
    assert accepted.status_code == 200, accepted.json()
    result = accepted.json()["results"][0]
    assert result["f_statistic"] == 13.5
    assert abs(result["p_value"] - 0.0213116411287567) < 1e-10
    assert accepted.json()["input_summary"]["matrix_retained"] is False

    invalid = client.post(
        "/chemistry/omics/differential",
        json_body={**payload, "group_labels": ["control", "control", "control", "treated", "treated", "single"]},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert invalid.status_code == 422


def test_differential_endpoint_supports_welch_and_paired_tests(api_client):
    client, sessions = api_client
    with sessions() as db:
        user = make_user(db, "differential-two-group@example.org")
        user_id = user.id
    token = create_access_token(str(user_id))
    headers = {"Authorization": f"Bearer {token}"}
    base = {
        "sample_ids": ["a1", "a2", "a3", "b1", "b2", "b3"],
        "group_labels": ["a", "a", "a", "b", "b", "b"],
        "feature_ids": ["feature"],
        "values": [[1], [2], [3], [4], [5], [6]],
    }
    welch = client.post("/chemistry/omics/differential", json_body={**base, "method": "welch_t"}, headers=headers)
    assert welch.status_code == 200, welch.json()
    assert welch.json()["results"][0]["p_value"] == pytest.approx(0.0213116411287567, rel=1e-8)
    paired = client.post(
        "/chemistry/omics/differential",
        json_body={**base, "values": [[1], [2], [3], [2], [4], [6]], "method": "paired_t", "pair_ids": ["p1", "p2", "p3", "p1", "p2", "p3"]},
        headers=headers,
    )
    assert paired.status_code == 200, paired.json()
    assert paired.json()["results"][0]["p_value"] == pytest.approx(1 - (12 / 14) ** 0.5, rel=1e-8)
    assert paired.json()["results"][0]["mean_difference_ci_95"]["confidence_level"] == 0.95


def test_authenticated_protein_sequence_endpoint_returns_mass_hydropathy_and_theoretical_pi(api_client):
    client, sessions = api_client
    with sessions() as db:
        user = make_user(db, "protein-descriptor-researcher@example.org")
        user_id = user.id
    headers = {"Authorization": f"Bearer {create_access_token(str(user_id))}"}
    response = client.post(
        "/chemistry/sequence/analyze",
        json_body={"sequence": "GG", "molecule_type": "protein"},
        headers=headers,
    )
    assert response.status_code == 200, response.json()
    properties = response.json()["protein_properties"]
    assert properties["average_molecular_weight_da"] == 132.119
    assert properties["gravy_kyte_doolittle"] == -0.4
    assert properties["theoretical_isoelectric_point_ph"] == 6.015
    assert "Henderson-Hasselbalch" in properties["isoelectric_point_method"]
    assert "free N- and C-termini" in properties["mass_assumption"]


@pytest.mark.skipif(shutil.which("obabel") is None, reason="Open Babel executable is unavailable")
def test_authenticated_openbabel_identity_endpoint_executes_compatible_engine(api_client):
    client, sessions = api_client
    with sessions() as db:
        user = make_user(db, "openbabel-identity-researcher@example.org")
        user_id = user.id
    headers = {"Authorization": f"Bearer {create_access_token(str(user_id))}"}
    response = client.post(
        "/chemistry/structure/identity",
        json_body={"smiles": "CCO"},
        headers=headers,
    )
    assert response.status_code == 200, response.json()
    result = response.json()
    assert result["canonical_smiles"] == "CCO"
    assert result["formula"] == "C2H6O"
    assert result["molecular_weight_g_mol"] == pytest.approx(46.0684, abs=0.0001)
    assert result["inchikey"] == "LFQSCWFLJHTTHZ-UHFFFAOYSA-N"
    assert result["method"]["software"].startswith("Open Babel 3.1.1")


def test_openbabel_identity_endpoint_remains_authenticated(api_client):
    client, _sessions = api_client
    response = client.post("/chemistry/structure/identity", json_body={"smiles": "CCO"})
    assert response.status_code == 401


def test_authenticated_sequence_alignment_endpoint_supports_local_method(api_client):
    client, sessions = api_client
    with sessions() as db:
        user = make_user(db, "local-alignment-researcher@example.org")
        user_id = user.id
    headers = {"Authorization": f"Bearer {create_access_token(str(user_id))}"}
    response = client.post(
        "/chemistry/sequence/align",
        json_body={"sequence_1": "TTACGTGG", "sequence_2": "CCACGTTT", "molecule_type": "dna", "alignment_type": "local"},
        headers=headers,
    )
    assert response.status_code == 200, response.json()
    assert response.json()["aligned_sequence_1"] == "ACGT"
    assert response.json()["aligned_sequence_2"] == "ACGT"
    assert response.json()["start_1_1based"] == 3
