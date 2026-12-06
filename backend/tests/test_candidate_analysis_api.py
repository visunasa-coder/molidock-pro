from test_api_security import api_client, make_user
from app.security import create_access_token


def test_authenticated_multiobjective_assay_api_executes_and_persists_owner_scoped_result(api_client):
    client, sessions = api_client
    with sessions() as db:
        owner = make_user(db, "multiobjective-owner@example.org")
        other = make_user(db, "multiobjective-other@example.org")
        owner_id, other_id = owner.id, other.id

    measurements = [
        {"measurement_id": "pA", "candidate_id": "A", "endpoint": "IC50", "value": 10, "unit": "nM", "assay_context": "enzyme assay 1", "source_reference": "dataset:pA"},
        {"measurement_id": "pB", "candidate_id": "B", "endpoint": "IC50", "value": 100, "unit": "nM", "assay_context": "enzyme assay 1", "source_reference": "dataset:pB"},
        {"measurement_id": "pC", "candidate_id": "C", "endpoint": "IC50", "value": 30, "unit": "nM", "assay_context": "enzyme assay 1", "source_reference": "dataset:pC"},
        {"measurement_id": "sA", "candidate_id": "A", "endpoint": "solubility", "value": 10, "unit": "uM", "direction": "max", "assay_context": "solubility assay 1", "source_reference": "dataset:sA"},
        {"measurement_id": "sB", "candidate_id": "B", "endpoint": "solubility", "value": 30, "unit": "uM", "direction": "max", "assay_context": "solubility assay 1", "source_reference": "dataset:sB"},
        {"measurement_id": "sC", "candidate_id": "C", "endpoint": "solubility", "value": 5, "unit": "uM", "direction": "max", "assay_context": "solubility assay 1", "source_reference": "dataset:sC"},
    ]
    owner_headers = {"Authorization": f"Bearer {create_access_token(str(owner_id))}"}
    response = client.post("/discovery/analysis/assays", json_body={
        "stage": "lead",
        "title": "synthetic multiobjective API fixture",
        "measurements": measurements,
        "multiobjective_group_ids": ["assay-group-1", "assay-group-2"],
    }, headers=owner_headers)
    assert response.status_code == 201, response.json()
    result = response.json()
    assert result["result"]["multiobjective_ranking"]["pareto_fronts"] == [["A", "B"], ["C"]]
    assert len(result["result"]["multiobjective_ranking"]["objectives"]) == 2
    assert result["input"]["multiobjective_group_ids"] == ["assay-group-1", "assay-group-2"]

    stored = client.get(f"/discovery/analysis/assays/{result['id']}", headers=owner_headers)
    assert stored.status_code == 200
    assert stored.json()["result"]["multiobjective_ranking"] == result["result"]["multiobjective_ranking"]
    other_headers = {"Authorization": f"Bearer {create_access_token(str(other_id))}"}
    denied = client.get(f"/discovery/analysis/assays/{result['id']}", headers=other_headers)
    assert denied.status_code == 404


def test_independent_hit_selection_api_persists_rule_and_scientific_rationale(api_client):
    client, sessions = api_client
    with sessions() as db:
        owner = make_user(db, "hit-selection-owner@example.org")
        owner_id = owner.id
    headers = {"Authorization": f"Bearer {create_access_token(str(owner_id))}"}
    measurements = [
        {"measurement_id": "A1", "candidate_id": "A", "endpoint": "IC50", "value": 10, "unit": "nM", "assay_context": "purified enzyme", "source_reference": "fixture:A1"},
        {"measurement_id": "A2", "candidate_id": "A", "endpoint": "IC50", "value": 20, "unit": "nM", "assay_context": "purified enzyme", "source_reference": "fixture:A2"},
        {"measurement_id": "B1", "candidate_id": "B", "endpoint": "IC50", "value": 100, "unit": "nM", "assay_context": "purified enzyme", "source_reference": "fixture:B1"},
    ]
    response = client.post("/discovery/analysis/assays", headers=headers, json_body={
        "stage": "hit", "title": "independent assay threshold selection", "measurements": measurements,
        "selection_group_id": "assay-group-1", "selection_threshold": 7.1, "minimum_replicates": 2,
    })
    assert response.status_code == 201, response.json()
    result = response.json()
    selection = result["result"]["hit_selection"]
    assert [item["candidate_id"] for item in selection["selected_candidates"]] == ["A"]
    assert selection["excluded_candidates"][0]["exclusion_reasons"] == ["threshold_not_met", "insufficient_replicates"]
    stored = client.get(f"/discovery/analysis/assays/{result['id']}", headers=headers)
    assert stored.status_code == 200
    assert stored.json()["input"]["selection_threshold"] == 7.1


def test_assay_analysis_api_handoff_is_consumable_by_rdplmi_reference_api(api_client):
    client, sessions = api_client
    with sessions() as db:
        owner = make_user(db, "assay-rdplmi-owner@example.org")
        other = make_user(db, "assay-rdplmi-other@example.org")
        owner_id, other_id = owner.id, other.id
    owner_headers = {"Authorization": f"Bearer {create_access_token(str(owner_id))}"}
    other_headers = {"Authorization": f"Bearer {create_access_token(str(other_id))}"}
    project_response = client.post("/rdplmi/projects", headers=owner_headers, json_body={
        "title": "Assay evidence review", "objective": "Review independent measurements", "input_type": "disease", "input_value": "Example disease",
    })
    assert project_response.status_code == 201, project_response.json()
    project_id = project_response.json()["id"]
    analysis_response = client.post("/discovery/analysis/assays", headers=owner_headers, json_body={
        "stage": "hit", "title": "External assay set", "measurements": [
            {"measurement_id": "x1", "candidate_id": "A", "endpoint": "IC50", "value": 10, "unit": "nM", "assay_context": "enzyme", "source_reference": "dataset:x1"},
            {"measurement_id": "x2", "candidate_id": "B", "endpoint": "IC50", "value": 30, "unit": "nM", "assay_context": "enzyme", "source_reference": "dataset:x2"},
        ],
    })
    assert analysis_response.status_code == 201, analysis_response.json()
    run_id = analysis_response.json()["id"]
    linked = client.post(f"/rdplmi/projects/{project_id}/assay-analyses/{run_id}", headers=owner_headers)
    assert linked.status_code == 201, linked.json()
    assert linked.json()["reference"]["stage_completion"] is False
    resolved = client.get(f"/rdplmi/projects/{project_id}/assay-analyses", headers=owner_headers)
    assert resolved.status_code == 200
    assert resolved.json()["items"][0]["analysis"]["id"] == run_id
    assert resolved.json()["items"][0]["analysis"]["result"]["groups"][0]["endpoint"] == "IC50"
    assert client.get(f"/rdplmi/projects/{project_id}/assay-analyses", headers=other_headers).status_code == 404


def test_independent_optimization_api_persists_parent_comparison(api_client):
    client, sessions = api_client
    with sessions() as db:
        owner = make_user(db, "optimization-comparison-owner@example.org")
        owner_id = owner.id
    headers = {"Authorization": f"Bearer {create_access_token(str(owner_id))}"}
    measurements = [
        {"measurement_id": "p1", "candidate_id": "Parent", "endpoint": "IC50", "value": 100, "unit": "nM", "assay_context": "enzyme assay", "source_reference": "dataset:p1"},
        {"measurement_id": "p2", "candidate_id": "Analog", "endpoint": "IC50", "value": 10, "unit": "nM", "assay_context": "enzyme assay", "source_reference": "dataset:p2"},
        {"measurement_id": "s1", "candidate_id": "Parent", "endpoint": "solubility", "value": 10, "unit": "uM", "direction": "max", "assay_context": "solubility assay", "source_reference": "dataset:s1"},
        {"measurement_id": "s2", "candidate_id": "Analog", "endpoint": "solubility", "value": 20, "unit": "uM", "direction": "max", "assay_context": "solubility assay", "source_reference": "dataset:s2"},
    ]
    response = client.post("/discovery/analysis/assays", headers=headers, json_body={
        "stage": "optimization", "title": "independent parent analog comparison", "measurements": measurements,
        "optimization_parent_candidate_id": "Parent", "optimization_group_ids": ["assay-group-1", "assay-group-2"],
    })
    assert response.status_code == 201, response.json()
    comparison = response.json()["result"]["optimization_comparison"]
    analog = comparison["analogs"][0]
    assert analog["candidate_id"] == "Analog"
    assert analog["objective_values"]["assay-group-1"]["relative_potency_fold"] == 10.0
    assert "no aggregate score" in comparison["limitations"][0]
    stored = client.get(f"/discovery/analysis/assays/{response.json()['id']}", headers=headers)
    assert stored.status_code == 200
    assert stored.json()["input"]["optimization_parent_candidate_id"] == "Parent"


def test_independent_lead_selection_api_ranks_supplied_assays_and_persists_criteria(api_client):
    client, sessions = api_client
    with sessions() as db:
        owner = make_user(db, "lead-selection-owner@example.org")
        owner_id = owner.id
    headers = {"Authorization": f"Bearer {create_access_token(str(owner_id))}"}
    measurements = [
        {"measurement_id": "a1", "candidate_id": "A", "endpoint": "IC50", "value": 10, "unit": "nM", "assay_context": "enzyme", "source_reference": "fixture:a1"},
        {"measurement_id": "a2", "candidate_id": "A", "endpoint": "IC50", "value": 12, "unit": "nM", "assay_context": "enzyme", "source_reference": "fixture:a2"},
        {"measurement_id": "b1", "candidate_id": "B", "endpoint": "IC50", "value": 5, "unit": "nM", "assay_context": "enzyme", "source_reference": "fixture:b1"},
        {"measurement_id": "c1", "candidate_id": "C", "endpoint": "IC50", "value": 100, "unit": "nM", "assay_context": "enzyme", "source_reference": "fixture:c1"},
        {"measurement_id": "sa1", "candidate_id": "A", "endpoint": "solubility", "value": 20, "unit": "uM", "direction": "max", "assay_context": "solubility", "source_reference": "fixture:sa1"},
        {"measurement_id": "sa2", "candidate_id": "A", "endpoint": "solubility", "value": 18, "unit": "uM", "direction": "max", "assay_context": "solubility", "source_reference": "fixture:sa2"},
        {"measurement_id": "sb1", "candidate_id": "B", "endpoint": "solubility", "value": 5, "unit": "uM", "direction": "max", "assay_context": "solubility", "source_reference": "fixture:sb1"},
        {"measurement_id": "sc1", "candidate_id": "C", "endpoint": "solubility", "value": 2, "unit": "uM", "direction": "max", "assay_context": "solubility", "source_reference": "fixture:sc1"},
    ]
    response = client.post("/discovery/analysis/assays", headers=headers, json_body={
        "stage": "lead", "title": "independent evidence-aware lead selection", "measurements": measurements,
        "multiobjective_group_ids": ["assay-group-1", "assay-group-2"],
        "lead_selection_max_pareto_layer": 1, "lead_selection_minimum_replicates": 2,
    })
    assert response.status_code == 201, response.json()
    selection = response.json()["result"]["lead_selection"]
    assert [item["candidate_id"] for item in selection["selected_candidates"]] == ["A"]
    assert selection["excluded_candidates"][0]["candidate_id"] == "B"
    saved = client.get(f"/discovery/analysis/assays/{response.json()['id']}", headers=headers)
    assert saved.status_code == 200
    assert saved.json()["input"]["lead_selection_max_pareto_layer"] == 1
