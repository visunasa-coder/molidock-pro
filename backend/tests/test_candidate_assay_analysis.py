import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.deps import get_current_user
from app.models import CandidateAnalysisRun, Plan, User
from app.routers.candidate_analysis import AssayAnalysisRequest, analyze_assays, get_assay_analysis, list_assay_analyses
from app.services.candidate_analysis import analyze_assay_rows, compare_optimization_analogs, select_assay_candidates, select_lead_candidates


def row(mid, cid, endpoint="IC50", value=100, unit="nM", context="enzyme assay", **extra):
    return {"measurement_id": mid, "candidate_id": cid, "endpoint": endpoint, "value": value, "unit": unit,
            "assay_context": context, "source_reference": f"dataset:{mid}", **extra}


def test_potency_units_replicates_ranking_and_endpoint_context_separation():
    result = analyze_assay_rows([row("m1", "A", value=100), row("m2", "A", value=0.1, unit="uM"),
                                 row("m3", "B", value=50), row("m4", "A", "Ki", 0.2, "uM"),
                                 row("m5", "C", value=25, context="cell assay")])
    assert len(result["groups"]) == 3
    ic50 = next(g for g in result["groups"] if g["endpoint"] == "IC50" and g["assay_context"] == "enzyme assay")
    assert ic50["candidates"][0]["candidate_id"] == "B"
    assert ic50["candidates"][1]["replicate_count"] == 2
    assert ic50["candidates"][1]["median"] == pytest.approx(7.0)
    assert ic50["candidates"][0]["pareto_layer"] == 1


def test_nonpotency_requires_unit_direction_and_duplicate_measurements_rejected():
    with pytest.raises(ValueError, match="unit and direction"):
        analyze_assay_rows([row("m", "A", "solubility", 2, "mg/L")])
    with pytest.raises(ValueError, match="unique"):
        analyze_assay_rows([row("m", "A"), row("m", "B")])
    result = analyze_assay_rows([row("m1", "A", "solubility", 2, "mg/L", direction="max"),
                                 row("m2", "B", "solubility", 1, "mg/L", direction="max")])
    assert result["groups"][0]["candidates"][0]["candidate_id"] == "A"


def test_unicode_micromolar_unit_normalizes_to_molar_potency():
    result = analyze_assay_rows([row("micro", "A", value=1, unit="\u00b5M")])
    assert result["groups"][0]["normalized_unit"] == "pActivity (Molar; endpoint-specific)"
    assert result["groups"][0]["candidates"][0]["median"] == pytest.approx(6.0)


def test_scalar_pareto_layers_match_direction_and_group_ties():
    result = analyze_assay_rows([
        row("m1", "A", value=100), row("m2", "B", value=50),
        row("m3", "C", value=50), row("m4", "D", value=1000),
        row("m5", "E", "solubility", value=1, unit="mg/L", direction="min"),
        row("m6", "F", "solubility", value=2, unit="mg/L", direction="min"),
    ])
    potency = next(group for group in result["groups"] if group["endpoint"] == "IC50")
    layers = {item["candidate_id"]: item["pareto_layer"] for item in potency["candidates"]}
    assert layers == {"A": 2, "B": 1, "C": 1, "D": 3}
    assert potency["pareto_fronts"] == [["B", "C"], ["A"], ["D"]]
    solubility = next(group for group in result["groups"] if group["endpoint"] == "solubility")
    assert {item["candidate_id"]: item["pareto_layer"] for item in solubility["candidates"]} == {"E": 1, "F": 2}


def test_pareto_ranking_scales_to_candidate_limit():
    rows = [row(f"m{i}", f"C{i:03d}", value=501 - i) for i in range(1, 501)]
    result = analyze_assay_rows(rows)
    candidates = result["groups"][0]["candidates"]
    assert len(candidates) == 500
    assert candidates[0]["pareto_layer"] == 1
    assert candidates[-1]["pareto_layer"] == 500


def test_selected_complete_case_assay_objectives_produce_real_pareto_fronts():
    rows = [
        row("pA", "A", "IC50", 10, "nM"), row("pB", "B", "IC50", 100, "nM"),
        row("pC", "C", "IC50", 30, "nM"), row("pD", "D", "IC50", 1000, "nM"),
        row("sA", "A", "solubility", 10, "uM", direction="max"),
        row("sB", "B", "solubility", 30, "uM", direction="max"),
        row("sC", "C", "solubility", 5, "uM", direction="max"),
        row("sD", "D", "solubility", 2, "uM", direction="max"),
    ]
    result = analyze_assay_rows(rows, multiobjective_group_ids=["assay-group-1", "assay-group-2"])
    ranking = result["multiobjective_ranking"]
    assert ranking["pareto_fronts"] == [["A", "B"], ["C"], ["D"]]
    assert ranking["candidates"][0]["objective_values"]["assay-group-1"]["median"] == pytest.approx(8.0)
    assert len(ranking["objectives"]) == 2
    assert "not averaged" in ranking["limitations"][0]


def test_hit_selection_applies_explicit_context_bound_threshold_and_replicates():
    rows = [
        row("a1", "A", value=10), row("a2", "A", value=20),
        row("b1", "B", value=100), row("c1", "C", value=5, context="cell assay"),
    ]
    result = analyze_assay_rows(rows)
    enzyme = next(group for group in result["groups"] if group["assay_context"] == "enzyme assay")
    # IC50 is normalized to pActivity; a threshold of 7.1 is stricter than 100 nM.
    selected = select_assay_candidates(result, group_id=enzyme["group_id"], threshold=7.1, minimum_replicates=2)
    assert [item["candidate_id"] for item in selected["selected_candidates"]] == ["A"]
    excluded = {item["candidate_id"]: item["exclusion_reasons"] for item in selected["excluded_candidates"]}
    assert excluded == {"B": ["threshold_not_met", "insufficient_replicates"]}
    assert selected["selection_rule"]["assay_context"] == "enzyme assay"


def test_hit_selection_rejects_unknown_group_and_invalid_replicate_minimum():
    result = analyze_assay_rows([row("a", "A")])
    with pytest.raises(ValueError, match="group present"):
        select_assay_candidates(result, group_id="missing", threshold=5)
    with pytest.raises(ValueError, match="replicate count"):
        select_assay_candidates(result, group_id="assay-group-1", threshold=5, minimum_replicates=0)


def test_independent_optimization_compares_supplied_analogs_with_parent_per_assay_group():
    rows = [
        row("pP", "Parent", "IC50", 100, "nM"), row("pA", "Analog-A", "IC50", 10, "nM"), row("pB", "Analog-B", "IC50", 100, "nM"),
        row("sP", "Parent", "solubility", 10, "uM", direction="max"),
        row("sA", "Analog-A", "solubility", 20, "uM", direction="max"),
        row("sB", "Analog-B", "solubility", 5, "uM", direction="max"),
    ]
    analysis = analyze_assay_rows(rows)
    comparison = compare_optimization_analogs(analysis, parent_candidate_id="Parent", group_ids=["assay-group-1", "assay-group-2"])
    by_candidate = {item["candidate_id"]: item for item in comparison["analogs"]}
    potency = by_candidate["Analog-A"]["objective_values"]["assay-group-1"]
    assert potency["relative_potency_fold"] == pytest.approx(10.0)
    assert potency["directional_change"] == pytest.approx(1.0)
    solubility = by_candidate["Analog-A"]["objective_values"]["assay-group-2"]
    assert solubility["directional_percent_change"] == pytest.approx(100.0)
    assert len(comparison["objectives"]) == 2
    assert "no aggregate score" in comparison["limitations"][0]


def test_optimization_comparison_rejects_missing_parent_or_incomplete_objective_set():
    analysis = analyze_assay_rows([
        row("pA", "Parent", "IC50", 100, "nM"), row("pB", "Analog", "IC50", 10, "nM"),
        row("sA", "Parent", "solubility", 10, "uM", direction="max"),
    ])
    with pytest.raises(ValueError, match="complete candidate set"):
        compare_optimization_analogs(analysis, parent_candidate_id="Parent", group_ids=["assay-group-1", "assay-group-2"])
    with pytest.raises(ValueError, match="not present"):
        compare_optimization_analogs(analysis, parent_candidate_id="Missing", group_ids=["assay-group-1"])


def test_lead_selection_uses_complete_case_pareto_layers_and_minimum_replicates():
    rows = [
        row("a1", "A", "IC50", 10, "nM"), row("a2", "A", "IC50", 12, "nM"),
        row("b1", "B", "IC50", 5, "nM"),
        row("c1", "C", "IC50", 100, "nM"),
        row("sa1", "A", "solubility", 20, "uM", direction="max"),
        row("sa2", "A", "solubility", 18, "uM", direction="max"),
        row("sb1", "B", "solubility", 5, "uM", direction="max"),
        row("sc1", "C", "solubility", 2, "uM", direction="max"),
    ]
    result = analyze_assay_rows(rows, multiobjective_group_ids=["assay-group-1", "assay-group-2"])
    selection = select_lead_candidates(result, maximum_pareto_layer=1, minimum_replicates=2)
    assert [item["candidate_id"] for item in selection["selected_candidates"]] == ["A"]
    excluded = {item["candidate_id"]: item["exclusion_reasons"] for item in selection["excluded_candidates"]}
    assert excluded["B"] == ["insufficient_replicates_in_at_least_one_objective"]
    assert "do not establish lead quality" in selection["limitations"][1]


def test_lead_selection_requires_multiple_ranked_objectives():
    result = analyze_assay_rows([row("a", "A")])
    with pytest.raises(ValueError, match="at least two assay objectives"):
        select_lead_candidates(result, maximum_pareto_layer=1)


def test_multiobjective_ranking_rejects_missing_values_and_mixed_evidence():
    incomplete = [
        row("pA", "A", "IC50", 10, "nM"), row("pB", "B", "IC50", 20, "nM"),
        row("sA", "A", "solubility", 10, "uM", direction="max"),
    ]
    with pytest.raises(ValueError, match="same complete candidate set"):
        analyze_assay_rows(incomplete, multiobjective_group_ids=["assay-group-1", "assay-group-2"])
    mixed = [
        row("pA", "A", "IC50", 10, "nM", evidence_class="experimental_measurement"),
        row("pB", "B", "IC50", 20, "nM", evidence_class="experimental_measurement"),
        row("sA", "A", "solubility", 10, "uM", direction="max", evidence_class="computational_prediction"),
        row("sB", "B", "solubility", 20, "uM", direction="max", evidence_class="computational_prediction"),
    ]
    with pytest.raises(ValueError, match="cannot mix evidence classes"):
        analyze_assay_rows(mixed, multiobjective_group_ids=["assay-group-1", "assay-group-2"])


def test_multiobjective_ranking_keeps_distinct_potency_endpoints_separate():
    rows = [
        row("iA", "A", "IC50", 10, "nM"), row("iB", "B", "IC50", 20, "nM"),
        row("kA", "A", "Ki", 10, "nM"), row("kB", "B", "Ki", 20, "nM"),
    ]
    with pytest.raises(ValueError, match="must remain separate"):
        analyze_assay_rows(rows, multiobjective_group_ids=["assay-group-1", "assay-group-2"])


def test_analysis_persistence_and_owner_scoped_lookup():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    try:
        with Session(engine, expire_on_commit=False) as db:
            owner = User(email="assay-owner@example.org", password_hash="test", plan=Plan.lab)
            other = User(email="assay-other@example.org", password_hash="test", plan=Plan.lab)
            db.add_all([owner, other]); db.commit()
            payload = AssayAnalysisRequest(stage="lead", title="external assay set", measurements=[row("m1", "A"), row("m2", "B", value=20)])
            stored = analyze_assays(payload, db, owner)
            assert db.get(CandidateAnalysisRun, stored["id"]).result_json["measurements_received"] == 2
            assert list_assay_analyses("lead", db, owner)[0]["id"] == stored["id"]
            assert get_assay_analysis(stored["id"], db, owner)["result"]["candidate_count"] == 2
            multi_payload = AssayAnalysisRequest(stage="lead", title="independent multiobjective set", measurements=[
                row("pA", "A", "IC50", 10, "nM"), row("pB", "B", "IC50", 100, "nM"),
                row("sA", "A", "solubility", 10, "uM", direction="max"),
                row("sB", "B", "solubility", 30, "uM", direction="max"),
            ], multiobjective_group_ids=["assay-group-1", "assay-group-2"])
            multi_run = analyze_assays(multi_payload, db, owner)
            assert multi_run["result"]["multiobjective_ranking"]["pareto_fronts"] == [["A", "B"]]
            assert db.get(CandidateAnalysisRun, multi_run["id"]).result_json["multiobjective_ranking"] is not None
            from fastapi import HTTPException
            with pytest.raises(HTTPException) as denied:
                get_assay_analysis(stored["id"], db, other)
            assert denied.value.status_code == 404
    finally:
        Base.metadata.drop_all(engine)
        engine.dispose()
