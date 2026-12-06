import math

import pytest

from app.services.differential_statistics import analyze_one_way_anova, analyze_two_group_tests
from app.routers.chemistry import DifferentialAnalysisRequest, analyze_processed_differential_route


def test_one_way_anova_matches_reference_f_statistic_and_survival_probability():
    result = analyze_one_way_anova(
        sample_ids=["A1", "A2", "A3", "B1", "B2", "B3"],
        group_labels=["control"] * 3 + ["treated"] * 3,
        feature_ids=["feature-1"],
        values=[[1], [2], [3], [4], [5], [6]],
    )
    row = result["results"][0]
    assert row["f_statistic"] == pytest.approx(13.5, rel=1e-12)
    assert row["p_value"] == pytest.approx(0.0213116411287567, rel=1e-8)
    assert row["q_value_bh"] == row["p_value"]
    assert row["eta_squared"] == pytest.approx(0.7714285714285715)
    assert row["group_summaries"] == [
        {"group": "control", "n": 3, "mean": 2.0, "standard_deviation": 1.0},
        {"group": "treated", "n": 3, "mean": 5.0, "standard_deviation": 1.0},
    ]
    assert result["input_summary"]["matrix_retained"] is False


def test_authenticated_router_operation_returns_real_statistics():
    payload = DifferentialAnalysisRequest(
        sample_ids=["A1", "A2", "A3", "B1", "B2", "B3"],
        group_labels=["control"] * 3 + ["treated"] * 3,
        feature_ids=["feature-1"],
        values=[[1], [2], [3], [4], [5], [6]],
    )
    result = analyze_processed_differential_route(payload, user=None)
    assert result["results"][0]["f_statistic"] == pytest.approx(13.5)
    assert result["results"][0]["p_value"] == pytest.approx(0.0213116411287567, rel=1e-8)
    assert result["method"]["name"] == "Classical one-way fixed-effect ANOVA per feature"


def test_benjamini_hochberg_adjusts_multiple_features_and_sorts_results():
    result = analyze_one_way_anova(
        ["a1", "a2", "b1", "b2"], ["a", "a", "b", "b"],
        ["strong", "constant", "weak"],
        [[1, 4, 1], [2, 4, 2], [5, 4, 2], [6, 4, 3]],
    )
    rows = {row["feature_id"]: row for row in result["results"]}
    assert rows["strong"]["p_value"] < rows["weak"]["p_value"]
    assert rows["strong"]["q_value_bh"] >= rows["strong"]["p_value"]
    assert rows["constant"]["status"] == "constant_feature"
    assert rows["constant"]["p_value"] == 1.0
    assert result["results"] == sorted(result["results"], key=lambda row: (row["q_value_bh"], row["p_value"], row["feature_id"]))


def test_one_way_anova_is_invariant_to_common_translation_and_positive_scale():
    base = analyze_one_way_anova(
        ["a1", "a2", "b1", "b2"], ["a", "a", "b", "b"], ["x"],
        [[1], [2], [4], [7]],
    )["results"][0]
    shifted = analyze_one_way_anova(
        ["a1", "a2", "b1", "b2"], ["a", "a", "b", "b"], ["x"],
        [[1010], [1020], [1040], [1070]],
    )["results"][0]
    assert shifted["f_statistic"] == pytest.approx(base["f_statistic"])
    assert shifted["p_value"] == pytest.approx(base["p_value"])
    assert shifted["eta_squared"] == pytest.approx(base["eta_squared"])


def test_zero_within_group_variance_is_reported_without_infinite_json_value():
    row = analyze_one_way_anova(
        ["a1", "a2", "b1", "b2"], ["a", "a", "b", "b"], ["x"],
        [[1], [1], [2], [2]],
    )["results"][0]
    assert row["status"] == "zero_within_group_variance"
    assert row["f_statistic"] is None
    assert row["p_value"] == 0.0
    assert math.isfinite(row["q_value_bh"])


def test_welch_test_matches_equal_variance_reference_case():
    result = analyze_two_group_tests(
        ["a1", "a2", "a3", "b1", "b2", "b3"], ["a"] * 3 + ["b"] * 3,
        ["feature"], [[1], [2], [3], [4], [5], [6]], test="welch",
    )
    row = result["results"][0]
    assert row["t_statistic"] == pytest.approx(3.6742346141747673)
    assert row["degrees_of_freedom"] == pytest.approx(4.0)
    assert row["p_value"] == pytest.approx(0.0213116411287567, rel=1e-8)
    assert row["q_value_bh"] == row["p_value"]
    assert row["mean_difference_group_2_minus_group_1"] == pytest.approx(3.0)
    assert row["mean_difference_ci_95"]["lower"] == pytest.approx(0.7330420645)
    assert row["mean_difference_ci_95"]["upper"] == pytest.approx(5.2669579355)


def test_paired_test_uses_pair_identifiers_and_matches_df2_reference():
    result = analyze_two_group_tests(
        ["a1", "a2", "a3", "b1", "b2", "b3"], ["a"] * 3 + ["b"] * 3,
        ["feature"], [[1], [2], [3], [2], [4], [6]], test="paired",
        pair_ids=["p1", "p2", "p3", "p1", "p2", "p3"],
    )
    row = result["results"][0]
    assert row["t_statistic"] == pytest.approx(2 * math.sqrt(3))
    assert row["degrees_of_freedom"] == 2
    assert row["p_value"] == pytest.approx(1 - math.sqrt(12 / 14), rel=1e-9)
    assert row["mean_difference_ci_95"]["lower"] == pytest.approx(-0.4841377118)
    assert row["mean_difference_ci_95"]["upper"] == pytest.approx(4.4841377118)
    assert result["input_summary"]["paired"] is True


def test_paired_test_rejects_unmatched_pairs():
    with pytest.raises(ValueError, match="one observation in both groups"):
        analyze_two_group_tests(
            ["a1", "a2", "b1", "b2"], ["a", "a", "b", "b"], ["f"],
            [[1], [2], [3], [4]], test="paired", pair_ids=["p1", "p2", "p1", "p3"],
        )


@pytest.mark.parametrize("args, message", [
    ((["a", "b", "c"], ["x"] * 3, ["f"], [[1], [2], [3]]), "4 to"),
    ((["a", "b", "c", "d"], ["x", "x", "x", "y"], ["f"], [[1], [2], [3], [4]]), "at least two"),
    ((["a", "b", "c", "d"], ["x", "x", "y", "y"], ["f"], [[1], [2], [3]]), "one row per sample"),
    ((["a", "b", "c", "d"], ["x", "x", "y", "y"], ["f"], [[1], [2], [float("nan")], [4]]), "finite numbers"),
])
def test_invalid_differential_inputs_are_rejected(args, message):
    with pytest.raises(ValueError, match=message):
        analyze_one_way_anova(*args)
