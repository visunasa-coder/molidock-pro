"""Bounded one-way ANOVA for researcher-supplied processed feature matrices.

This is a classical per-feature group comparison. It does not perform raw
sequencing quantification, count normalization, batch correction, or post-hoc
contrasts. Each feature is tested independently and p-values are BH-adjusted.
"""

from __future__ import annotations

import math

MAX_SAMPLES = 40
MAX_FEATURES = 300
MAX_CELLS = 12_000
MAX_GROUPS = 10


def _beta_continued_fraction(a: float, b: float, x: float) -> float:
    """Evaluate the continued fraction in the regularized incomplete beta."""
    max_iterations = 300
    epsilon = 3.0e-14
    tiny = 1.0e-300
    qab = a + b
    qap = a + 1.0
    qam = a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < tiny:
        d = tiny
    d = 1.0 / d
    result = d
    for m in range(1, max_iterations + 1):
        m2 = 2 * m
        coefficient = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + coefficient * d
        if abs(d) < tiny:
            d = tiny
        c = 1.0 + coefficient / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        result *= d * c
        coefficient = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + coefficient * d
        if abs(d) < tiny:
            d = tiny
        c = 1.0 + coefficient / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        delta = d * c
        result *= delta
        if abs(delta - 1.0) < epsilon:
            return result
    raise ArithmeticError("Incomplete-beta evaluation did not converge within its iteration bound.")


def _regularized_beta(x: float, a: float, b: float) -> float:
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    front = math.exp(
        math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
        + a * math.log(x) + b * math.log1p(-x)
    )
    if x < (a + 1.0) / (a + b + 2.0):
        return front * _beta_continued_fraction(a, b, x) / a
    return 1.0 - front * _beta_continued_fraction(b, a, 1.0 - x) / b


def _f_survival(f_statistic: float, df_between: int, df_within: int) -> float:
    if f_statistic <= 0:
        return 1.0
    if math.isinf(f_statistic):
        return 0.0
    x = df_within / (df_within + df_between * f_statistic)
    return min(1.0, max(0.0, _regularized_beta(x, df_within / 2.0, df_between / 2.0)))


def _benjamini_hochberg(p_values: list[float]) -> list[float]:
    count = len(p_values)
    adjusted = [1.0] * count
    ordered = sorted(range(count), key=lambda index: (p_values[index], index))
    running = 1.0
    for rank_index in range(count - 1, -1, -1):
        source_index = ordered[rank_index]
        rank = rank_index + 1
        running = min(running, p_values[source_index] * count / rank)
        adjusted[source_index] = min(1.0, running)
    return adjusted


def analyze_one_way_anova(
    sample_ids: list[str],
    group_labels: list[str],
    feature_ids: list[str],
    values: list[list[float]],
) -> dict:
    """Run bounded independent-sample one-way ANOVA for each feature."""
    sample_count = len(sample_ids) if isinstance(sample_ids, list) else 0
    feature_count = len(feature_ids) if isinstance(feature_ids, list) else 0
    if not 4 <= sample_count <= MAX_SAMPLES:
        raise ValueError(f"Provide 4 to {MAX_SAMPLES} samples.")
    if not isinstance(group_labels, list) or len(group_labels) != sample_count:
        raise ValueError("Provide one group label per sample.")
    if any(not isinstance(item, str) or not item.strip() or len(item) > 80 for item in sample_ids):
        raise ValueError("Sample identifiers must be non-empty strings of at most 80 characters.")
    if len(set(sample_ids)) != sample_count:
        raise ValueError("Sample identifiers must be unique.")
    if any(not isinstance(item, str) or not item.strip() or len(item) > 80 for item in group_labels):
        raise ValueError("Group labels must be non-empty strings of at most 80 characters.")
    groups = sorted(set(group_labels))
    if not 2 <= len(groups) <= MAX_GROUPS:
        raise ValueError(f"Provide between 2 and {MAX_GROUPS} distinct groups.")
    group_indices = {group: [i for i, label in enumerate(group_labels) if label == group] for group in groups}
    if any(len(indices) < 2 for indices in group_indices.values()):
        raise ValueError("Each group needs at least two independent samples.")
    if not 1 <= feature_count <= MAX_FEATURES:
        raise ValueError(f"Provide 1 to {MAX_FEATURES} feature identifiers.")
    if any(not isinstance(item, str) or not item.strip() or len(item) > 120 for item in feature_ids):
        raise ValueError("Feature identifiers must be non-empty strings of at most 120 characters.")
    if len(set(feature_ids)) != feature_count:
        raise ValueError("Feature identifiers must be unique.")
    if not isinstance(values, list) or len(values) != sample_count:
        raise ValueError("Values must have one row per sample.")
    if sample_count * feature_count > MAX_CELLS:
        raise ValueError(f"Input exceeds the {MAX_CELLS:,}-cell analysis limit.")
    matrix: list[list[float]] = []
    for row in values:
        if not isinstance(row, list) or len(row) != feature_count:
            raise ValueError("Each sample row must contain one value per feature.")
        try:
            converted = [float(value) for value in row]
        except (TypeError, ValueError, OverflowError):
            raise ValueError("Matrix values must be finite numbers.") from None
        if not all(math.isfinite(value) for value in converted):
            raise ValueError("Matrix values must be finite numbers; resolve missing values first.")
        if any(abs(value) > 1.0e100 for value in converted):
            raise ValueError("Absolute matrix values must not exceed 1e100 to keep sums of squares numerically bounded.")
        matrix.append(converted)

    df_between = len(groups) - 1
    df_within = sample_count - len(groups)
    raw_rows = []
    p_values = []
    for feature_index, feature_id in enumerate(feature_ids):
        group_values = {
            group: [matrix[index][feature_index] for index in group_indices[group]]
            for group in groups
        }
        means = {group: sum(items) / len(items) for group, items in group_values.items()}
        grand_mean = sum(sum(items) for items in group_values.values()) / sample_count
        ss_between = sum(len(group_values[group]) * (means[group] - grand_mean) ** 2 for group in groups)
        ss_within = sum(sum((value - means[group]) ** 2 for value in group_values[group]) for group in groups)
        total_ss = ss_between + ss_within
        ms_between = ss_between / df_between
        ms_within = ss_within / df_within
        status = "ok"
        if ms_within == 0.0:
            if ms_between == 0.0:
                f_statistic, p_value = 0.0, 1.0
                status = "constant_feature"
            else:
                f_statistic, p_value = None, 0.0
                status = "zero_within_group_variance"
        else:
            f_statistic = ms_between / ms_within
            p_value = _f_survival(f_statistic, df_between, df_within)
        summaries = []
        for group in groups:
            items = group_values[group]
            mean = means[group]
            variance = sum((value - mean) ** 2 for value in items) / (len(items) - 1)
            summaries.append({
                "group": group,
                "n": len(items),
                "mean": mean,
                "standard_deviation": math.sqrt(variance),
            })
        raw_rows.append({
            "feature_id": feature_id,
            "group_summaries": summaries,
            "degrees_of_freedom": {"between": df_between, "within": df_within},
            "f_statistic": f_statistic,
            "p_value": p_value,
            "eta_squared": ss_between / total_ss if total_ss else 0.0,
            "status": status,
        })
        p_values.append(p_value)

    q_values = _benjamini_hochberg(p_values)
    for row, q_value in zip(raw_rows, q_values):
        row["q_value_bh"] = q_value
    raw_rows.sort(key=lambda row: (row["q_value_bh"], row["p_value"], row["feature_id"]))
    return {
        "method": {
            "name": "Classical one-way fixed-effect ANOVA per feature",
            "multiple_testing": "Benjamini-Hochberg false-discovery-rate adjustment across submitted features",
            "assumptions": [
                "Independent observations within and between groups.",
                "Approximately normal residuals within each group.",
                "Approximately equal within-group variances.",
            ],
            "limitations": "For researcher-supplied processed measurements only; not raw RNA-seq count analysis, normalization, batch correction, post-hoc testing, causal inference, or clinical interpretation. Review design, residuals, variance assumptions, effect sizes, and missingness before inference.",
        },
        "input_summary": {
            "sample_count": sample_count,
            "feature_count": feature_count,
            "group_counts": {group: len(group_indices[group]) for group in groups},
            "matrix_retained": False,
        },
        "results": raw_rows,
        "provenance": "All measurements, feature identifiers, group labels, and sample identifiers were supplied directly by the researcher; this operation does not retrieve reference data.",
    }


def _t_two_sided_p_value(t_statistic: float, degrees_of_freedom: float) -> float:
    if math.isinf(t_statistic):
        return 0.0
    x = degrees_of_freedom / (degrees_of_freedom + t_statistic * t_statistic)
    return min(1.0, max(0.0, _regularized_beta(x, degrees_of_freedom / 2.0, 0.5)))


def _t_critical_two_sided_95(degrees_of_freedom: float) -> float:
    """Invert the same Student-t tail calculation used for reported p-values."""
    if not math.isfinite(degrees_of_freedom) or degrees_of_freedom <= 0:
        raise ValueError("Degrees of freedom must be positive and finite.")
    lower, upper = 0.0, 1.0
    for _ in range(32):
        if _t_two_sided_p_value(upper, degrees_of_freedom) <= 0.05:
            break
        upper *= 2.0
    else:
        raise ArithmeticError("Could not bracket the 95% Student-t critical value.")
    for _ in range(60):
        midpoint = (lower + upper) / 2.0
        if _t_two_sided_p_value(midpoint, degrees_of_freedom) > 0.05:
            lower = midpoint
        else:
            upper = midpoint
    return (lower + upper) / 2.0


def analyze_two_group_tests(
    sample_ids: list[str],
    group_labels: list[str],
    feature_ids: list[str],
    values: list[list[float]],
    *,
    test: str = "welch",
    pair_ids: list[str] | None = None,
) -> dict:
    """Compare two groups per feature using Welch or matched-pair t tests.

    This tests researcher-supplied processed continuous measurements. It does
    not support count models, covariates, repeated-measures beyond paired
    differences, or causal inference.
    """
    if test not in {"welch", "paired"}:
        raise ValueError("Select the Welch independent-samples or paired t test.")
    # Reuse the bounded input and finite-value validation of the ANOVA path.
    validated = analyze_one_way_anova(sample_ids, group_labels, feature_ids, values)
    del validated
    groups = sorted(set(group_labels))
    if len(groups) != 2:
        raise ValueError("Two-group t tests require exactly two groups.")
    indices = {group: [i for i, label in enumerate(group_labels) if label == group] for group in groups}
    if test == "paired":
        if not isinstance(pair_ids, list) or len(pair_ids) != len(sample_ids):
            raise ValueError("Paired tests require one pair identifier per sample.")
        if any(not isinstance(item, str) or not item.strip() or len(item) > 80 for item in pair_ids):
            raise ValueError("Pair identifiers must be non-empty strings of at most 80 characters.")
        by_group = {
            group: {pair_ids[i]: i for i in indices[group]}
            for group in groups
        }
        if any(len(by_group[group]) != len(indices[group]) for group in groups):
            raise ValueError("Pair identifiers must be unique within each group.")
        if set(by_group[groups[0]]) != set(by_group[groups[1]]):
            raise ValueError("Each pair identifier must have one observation in both groups.")
        pair_order = sorted(by_group[groups[0]])

    rows: list[dict] = []
    p_values: list[float] = []
    for feature_index, feature_id in enumerate(feature_ids):
        group_values = {
            group: [float(values[i][feature_index]) for i in indices[group]]
            for group in groups
        }
        means = {group: sum(items) / len(items) for group, items in group_values.items()}
        mean_difference = means[groups[1]] - means[groups[0]]
        if test == "welch":
            variances = {
                group: sum((x - means[group]) ** 2 for x in group_values[group]) / (len(group_values[group]) - 1)
                for group in groups
            }
            terms = [variances[g] / len(group_values[g]) for g in groups]
            standard_error = math.sqrt(sum(terms))
            if standard_error == 0.0:
                degrees = float(len(sample_ids) - 2)
                t_statistic = 0.0 if mean_difference == 0.0 else math.copysign(math.inf, mean_difference)
                status = "equal_constant_groups" if mean_difference == 0.0 else "zero_within_group_variance"
            else:
                term_sum = sum(terms)
                denominator = sum((terms[i] / term_sum) ** 2 / (len(group_values[g]) - 1) for i, g in enumerate(groups))
                degrees = 1.0 / denominator if denominator else float(len(sample_ids) - 2)
                t_statistic = mean_difference / standard_error
                status = "ok"
            method = "Welch two-sample t test"
            limitations = "Independent samples; approximately normal within-group residuals; does not assume equal variances."
        else:
            differences = [
                float(values[by_group[groups[1]][pair]][feature_index])
                - float(values[by_group[groups[0]][pair]][feature_index])
                for pair in pair_order
            ]
            mean_difference = sum(differences) / len(differences)
            variance = sum((x - mean_difference) ** 2 for x in differences) / (len(differences) - 1)
            standard_error = math.sqrt(variance / len(differences))
            degrees = float(len(differences) - 1)
            if standard_error == 0.0:
                t_statistic = 0.0 if mean_difference == 0.0 else math.copysign(math.inf, mean_difference)
                status = "equal_zero_differences" if mean_difference == 0.0 else "zero_difference_variance"
            else:
                t_statistic = mean_difference / standard_error
                status = "ok"
            method = "Paired two-sided t test"
            limitations = "Pair identifiers define matched observations; inference assumes independent pairs and approximately normal paired differences."
        p_value = _t_two_sided_p_value(t_statistic, degrees)
        critical_95 = _t_critical_two_sided_95(degrees)
        p_values.append(p_value)
        rows.append({
            "feature_id": feature_id,
            "group_means": {group: means[group] for group in groups},
            "mean_difference_group_2_minus_group_1": mean_difference,
            "standard_error": standard_error,
            "t_statistic": None if not math.isfinite(t_statistic) else t_statistic,
            "degrees_of_freedom": degrees,
            "mean_difference_ci_95": {
                "lower": mean_difference - critical_95 * standard_error,
                "upper": mean_difference + critical_95 * standard_error,
                "confidence_level": 0.95,
                "method": "two-sided Student-t interval using the test-specific degrees of freedom",
            },
            "p_value": p_value,
            "status": status,
        })
    q_values = _benjamini_hochberg(p_values)
    for row, q_value in zip(rows, q_values):
        row["q_value_bh"] = q_value
    rows.sort(key=lambda row: (row["q_value_bh"], row["p_value"], row["feature_id"]))
    return {
        "method": {
            "name": method,
            "multiple_testing": "Benjamini-Hochberg false-discovery-rate adjustment across submitted features",
            "assumptions": [limitations],
            "limitations": "Processed continuous values only; no raw sequencing count model, covariate adjustment, post-hoc analysis, causal inference, or clinical interpretation.",
        },
        "input_summary": {"sample_count": len(sample_ids), "feature_count": len(feature_ids), "group_counts": {g: len(indices[g]) for g in groups}, "paired": test == "paired", "matrix_retained": False},
        "results": rows,
        "provenance": "All inputs were supplied by the researcher; no reference data was retrieved.",
    }
