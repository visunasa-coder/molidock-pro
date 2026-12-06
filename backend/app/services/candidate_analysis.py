"""Transparent assay grouping and multicriteria Pareto ranking."""
from collections import defaultdict
from math import isfinite, log10
from statistics import median

POTENCY_UNITS_TO_MOLAR = {"M": 1.0, "mM": 1e-3, "uM": 1e-6, "\u00b5M": 1e-6, "nM": 1e-9, "pM": 1e-12}
POTENCY_ENDPOINTS = {"IC50", "EC50", "Ki", "Kd"}
MAX_ROWS = 5000
MAX_CANDIDATES = 500


def analyze_assay_rows(rows: list[dict], *, multiobjective_group_ids: list[str] | None = None) -> dict:
    if not rows or len(rows) > MAX_ROWS:
        raise ValueError(f"Provide 1 to {MAX_ROWS} measurement rows.")
    groups: dict[tuple, dict] = {}
    ids = set()
    for index, row in enumerate(rows, 1):
        measurement_id = str(row.get("measurement_id", "")).strip()
        candidate = str(row.get("candidate_id", "")).strip()
        endpoint = str(row.get("endpoint", "")).strip()
        unit = str(row.get("unit", "")).strip()
        context = str(row.get("assay_context", "")).strip()
        source = str(row.get("source_reference", "")).strip()
        evidence = str(row.get("evidence_class", "experimental_measurement")).strip()
        try:
            value = float(row["value"])
        except (KeyError, TypeError, ValueError):
            raise ValueError(f"Row {index}: value must be a finite number.") from None
        if not measurement_id or len(measurement_id) > 160 or measurement_id in ids:
            raise ValueError(f"Row {index}: measurement_id must be unique and 1-160 characters.")
        ids.add(measurement_id)
        if not candidate or len(candidate) > 160:
            raise ValueError(f"Row {index}: candidate_id must be 1-160 characters.")
        if not endpoint or len(endpoint) > 80 or not context or len(context) > 300:
            raise ValueError(f"Row {index}: endpoint and assay_context are required and bounded.")
        if not source or len(source) > 1000:
            raise ValueError(f"Row {index}: source_reference is required (DOI, accession, or dataset row).")
        if not evidence or len(evidence) > 40:
            raise ValueError(f"Row {index}: evidence_class must be bounded.")
        if not isfinite(value) or value <= 0:
            raise ValueError(f"Row {index}: measurement value must be positive and finite.")
        if endpoint in POTENCY_ENDPOINTS:
            if unit not in POTENCY_UNITS_TO_MOLAR:
                raise ValueError(f"Row {index}: unsupported concentration unit for {endpoint}.")
            normalized = -log10(value * POTENCY_UNITS_TO_MOLAR[unit])
            normalized_unit, direction = "pActivity (Molar; endpoint-specific)", "max"
        else:
            normalized = value
            direction = str(row.get("direction", "")).lower()
            if not unit or len(unit) > 40 or direction not in {"max", "min"}:
                raise ValueError(f"Row {index}: non-potency endpoints require a unit and direction max/min.")
            normalized_unit = unit
        key = (endpoint, context, evidence, normalized_unit, direction)
        group = groups.setdefault(key, {"endpoint": endpoint, "assay_context": context, "evidence_class": evidence,
            "normalized_unit": normalized_unit, "direction": direction, "values": defaultdict(list),
            "sources": defaultdict(list), "measurement_ids": defaultdict(list)})
        group["values"][candidate].append(normalized)
        group["sources"][candidate].append(source)
        group["measurement_ids"][candidate].append(measurement_id)
    candidate_ids = sorted({candidate for group in groups.values() for candidate in group["values"]})
    if len(candidate_ids) > MAX_CANDIDATES:
        raise ValueError(f"At most {MAX_CANDIDATES} distinct candidates are supported per run.")
    group_results = []
    for group_index, group in enumerate(groups.values(), 1):
        values = group["values"]
        candidates = [{"candidate_id": candidate, "replicate_count": len(vals), "median": median(vals),
            "minimum": min(vals), "maximum": max(vals),
            "source_references": sorted(set(group["sources"][candidate])),
            "measurement_ids": group["measurement_ids"][candidate]} for candidate, vals in values.items()]
        direction = group["direction"]
        # Each group has exactly one comparable objective after endpoint,
        # context, evidence class, units, and direction were fixed above.
        # Therefore Pareto layers are simply the sorted distinct medians; the
        # prior repeated dominance scans were cubic for a fully ordered set.
        median_by_candidate = {candidate["candidate_id"]: candidate["median"] for candidate in candidates}
        ordered_medians = sorted(set(median_by_candidate.values()), reverse=direction == "max")
        layer_by_median = {value: index + 1 for index, value in enumerate(ordered_medians)}
        layer = {candidate: layer_by_median[value] for candidate, value in median_by_candidate.items()}
        candidates_by_median: dict[float, list[str]] = defaultdict(list)
        for candidate, value in median_by_candidate.items():
            candidates_by_median[value].append(candidate)
        fronts = [sorted(candidates_by_median[value]) for value in ordered_medians]
        for candidate in candidates:
            candidate["pareto_layer"] = layer[candidate["candidate_id"]]
            candidate["ranking_basis"] = f"Median within {group['endpoint']} / assay context; {direction} preferred"
        candidates.sort(key=lambda c: (c["pareto_layer"], -c["median"] if direction == "max" else c["median"], c["candidate_id"]))
        group_results.append({"group_id": f"assay-group-{group_index}", "endpoint": group["endpoint"],
            "assay_context": group["assay_context"], "evidence_class": group["evidence_class"],
            "normalized_unit": group["normalized_unit"], "direction": direction,
            "candidate_count": len(candidates), "pareto_fronts": fronts, "candidates": candidates})
    multiobjective = _rank_selected_objectives(group_results, multiobjective_group_ids or [])
    return {"analysis": "assay_grouping_and_pareto", "measurements_received": sum(len(v) for g in groups.values() for v in g["values"].values()),
        "candidate_count": len(candidate_ids), "candidate_ids": candidate_ids, "groups": group_results,
        "multiobjective_ranking": multiobjective,
        "limitations": ["Pareto layers are independent within identical endpoint, assay context, evidence class, unit, and direction groups.",
            "No activity is inferred from docking scores; no missing values are imputed.",
            "Source claims require researcher verification; this analysis does not establish experimental validity."]}


def select_assay_candidates(result: dict, *, group_id: str, threshold: float, minimum_replicates: int = 1) -> dict:
    """Apply an explicit researcher threshold to one scientifically comparable assay group.

    Values are compared only within the endpoint/context/evidence/unit group that
    produced them. Potency medians are pActivity (higher is stronger); other
    endpoint direction is supplied with the measurement records.
    """
    if not isfinite(float(threshold)):
        raise ValueError("Selection threshold must be finite.")
    if not isinstance(minimum_replicates, int) or not 1 <= minimum_replicates <= 100:
        raise ValueError("Minimum replicate count must be between 1 and 100.")
    group = next((item for item in result.get("groups", []) if item["group_id"] == group_id), None)
    if group is None:
        raise ValueError("Select an assay group present in this analysis.")
    direction = group["direction"]
    selected, excluded = [], []
    for candidate in group["candidates"]:
        passes_threshold = candidate["median"] >= threshold if direction == "max" else candidate["median"] <= threshold
        passes_replicates = candidate["replicate_count"] >= minimum_replicates
        entry = {
            "candidate_id": candidate["candidate_id"],
            "median": candidate["median"],
            "unit": group["normalized_unit"],
            "replicate_count": candidate["replicate_count"],
            "source_references": candidate["source_references"],
            "evidence_class": group["evidence_class"],
        }
        if passes_threshold and passes_replicates:
            selected.append(entry)
        else:
            reasons = []
            if not passes_threshold:
                reasons.append("threshold_not_met")
            if not passes_replicates:
                reasons.append("insufficient_replicates")
            excluded.append({**entry, "exclusion_reasons": reasons})
    selected.sort(key=lambda item: (-item["median"] if direction == "max" else item["median"], item["candidate_id"]))
    return {
        "method": "explicit assay-group threshold and replicate rule",
        "selection_rule": {
            "group_id": group_id,
            "endpoint": group["endpoint"],
            "assay_context": group["assay_context"],
            "evidence_class": group["evidence_class"],
            "unit": group["normalized_unit"],
            "direction": direction,
            "threshold": float(threshold),
            "minimum_replicates": minimum_replicates,
        },
        "selected_candidates": selected,
        "excluded_candidates": excluded,
        "limitations": [
            "Selection is an assay-data triage rule, not proof of target engagement, efficacy, safety, or clinical value.",
            "Thresholds apply only to the selected endpoint, assay context, evidence class, and unit.",
            "Source records and assay quality require researcher review; no values are imputed.",
        ],
    }


def compare_optimization_analogs(
    result: dict, *, parent_candidate_id: str, group_ids: list[str]
) -> dict:
    """Compare supplied analog measurements with a parent in matching assay groups.

    Every reported change remains tied to its own endpoint/context/unit. No
    aggregate optimization score or causal structure-activity claim is made.
    """
    parent_id = str(parent_candidate_id).strip()
    if not parent_id or len(parent_id) > 160:
        raise ValueError("A bounded parent candidate ID is required.")
    if not 1 <= len(group_ids) <= 10 or len(set(group_ids)) != len(group_ids):
        raise ValueError("Select 1 to 10 distinct assay groups for parent comparison.")
    by_id = {group["group_id"]: group for group in result.get("groups", [])}
    if any(group_id not in by_id for group_id in group_ids):
        raise ValueError("A selected assay group is missing from this analysis.")
    groups = [by_id[group_id] for group_id in group_ids]
    evidence_classes = {group["evidence_class"] for group in groups}
    if len(evidence_classes) != 1:
        raise ValueError("Analog comparison cannot mix evidence classes.")
    candidate_sets = [{item["candidate_id"] for item in group["candidates"]} for group in groups]
    if any(candidates != candidate_sets[0] for candidates in candidate_sets[1:]):
        raise ValueError("Selected assay groups must contain the same complete candidate set.")
    if parent_id not in candidate_sets[0]:
        raise ValueError("The selected parent is not present in every selected assay group.")

    parent_values: dict[str, dict] = {}
    analog_values: dict[str, dict[str, dict]] = defaultdict(dict)
    objective_metadata = []
    for group in groups:
        group_id = group["group_id"]
        objective_metadata.append({key: group[key] for key in (
            "group_id", "endpoint", "assay_context", "evidence_class", "normalized_unit", "direction"
        )})
        by_candidate = {item["candidate_id"]: item for item in group["candidates"]}
        parent = by_candidate[parent_id]
        parent_value = float(parent["median"])
        parent_values[group_id] = {"median": parent_value, "unit": group["normalized_unit"],
                                   "replicate_count": parent["replicate_count"],
                                   "source_references": parent["source_references"]}
        for candidate_id, candidate in by_candidate.items():
            if candidate_id == parent_id:
                continue
            value = float(candidate["median"])
            raw_change = value - parent_value
            favorable_change = raw_change if group["direction"] == "max" else -raw_change
            comparison = {
                "median": value,
                "unit": group["normalized_unit"],
                "replicate_count": candidate["replicate_count"],
                "source_references": candidate["source_references"],
                "change_from_parent": raw_change,
                "directional_change": favorable_change,
            }
            if group["endpoint"] in POTENCY_ENDPOINTS:
                comparison["relative_potency_fold"] = 10 ** raw_change if -300 <= raw_change <= 300 else None
            else:
                comparison["directional_percent_change"] = (
                    favorable_change / abs(parent_value) * 100 if parent_value != 0 else None
                )
            analog_values[candidate_id][group_id] = comparison

    return {
        "method": "within-group measured assay median comparison to supplied parent",
        "parent_candidate_id": parent_id,
        "evidence_class": next(iter(evidence_classes)),
        "objectives": objective_metadata,
        "parent_values": parent_values,
        "analogs": [
            {"candidate_id": candidate_id, "objective_values": analog_values[candidate_id]}
            for candidate_id in sorted(analog_values)
        ],
        "limitations": [
            "Changes are reported separately for each endpoint, assay context, evidence class, and unit; no aggregate score is calculated.",
            "A potency fold ratio is derived only from pActivity medians within the same named assay group.",
            "Measured associations do not establish that a structural change caused the activity change; confirm assay comparability and replicate quality.",
            "This analysis compares supplied structures or candidate identifiers and does not generate or validate chemical structures.",
        ],
    }


def select_lead_candidates(
    result: dict, *, maximum_pareto_layer: int, minimum_replicates: int = 1
) -> dict:
    """Apply explicit, complete-case lead criteria to a computed Pareto ranking."""
    if not isinstance(maximum_pareto_layer, int) or not 1 <= maximum_pareto_layer <= MAX_CANDIDATES:
        raise ValueError("Maximum Pareto layer must be between 1 and 500.")
    if not isinstance(minimum_replicates, int) or not 1 <= minimum_replicates <= 100:
        raise ValueError("Minimum replicate count must be between 1 and 100.")
    ranking = result.get("multiobjective_ranking")
    if not ranking or len(ranking.get("objectives", [])) < 2:
        raise ValueError("Lead selection requires a completed ranking of at least two assay objectives.")

    selected, excluded = [], []
    for candidate in ranking["candidates"]:
        objective_values = candidate["objective_values"]
        minimum_observed_replicates = min(item["replicate_count"] for item in objective_values.values())
        passes_front = candidate["pareto_layer"] <= maximum_pareto_layer
        passes_replicates = minimum_observed_replicates >= minimum_replicates
        entry = {
            "candidate_id": candidate["candidate_id"],
            "pareto_layer": candidate["pareto_layer"],
            "minimum_replicates_across_objectives": minimum_observed_replicates,
            "objective_values": objective_values,
        }
        if passes_front and passes_replicates:
            selected.append(entry)
        else:
            reasons = []
            if not passes_front:
                reasons.append("outside_selected_pareto_layers")
            if not passes_replicates:
                reasons.append("insufficient_replicates_in_at_least_one_objective")
            excluded.append({**entry, "exclusion_reasons": reasons})
    return {
        "method": "explicit Pareto-layer and minimum-replicate selection over separately reported measured objectives",
        "criteria": {
            "maximum_pareto_layer": maximum_pareto_layer,
            "minimum_replicates_per_objective": minimum_replicates,
            "objectives": ranking["objectives"],
            "evidence_class": ranking["evidence_class"],
        },
        "selected_candidates": selected,
        "excluded_candidates": excluded,
        "limitations": [
            "Selection applies only to the supplied complete-case assay objectives and evidence class; researcher review is required.",
            "Pareto layers do not establish lead quality, target engagement, efficacy, safety, or clinical value.",
            "Potency endpoints and assay contexts remain separately reported; no universal score or missing-value imputation is used.",
        ],
    }


def _rank_selected_objectives(groups: list[dict], group_ids: list[str]) -> dict | None:
    """Pareto-rank user-selected, complete-case assay objectives without averaging endpoints."""
    if not group_ids:
        return None
    if len(group_ids) < 2 or len(group_ids) > 10 or len(set(group_ids)) != len(group_ids):
        raise ValueError("Select 2 to 10 distinct assay groups for multiobjective ranking.")
    by_id = {group["group_id"]: group for group in groups}
    if any(group_id not in by_id for group_id in group_ids):
        raise ValueError("A selected assay group is missing from this analysis.")
    selected = [by_id[group_id] for group_id in group_ids]
    evidence_classes = {group["evidence_class"] for group in selected}
    if len(evidence_classes) != 1:
        raise ValueError("Multiobjective ranking cannot mix evidence classes.")
    selected_potency_endpoints = {group["endpoint"] for group in selected if group["endpoint"] in POTENCY_ENDPOINTS}
    if len(selected_potency_endpoints) > 1:
        raise ValueError("IC50, EC50, Ki, and Kd must remain separate; select at most one potency endpoint per multiobjective ranking.")
    candidate_sets = [{item["candidate_id"] for item in group["candidates"]} for group in selected]
    if any(candidate_ids != candidate_sets[0] for candidate_ids in candidate_sets[1:]):
        raise ValueError("Selected objectives must contain the same complete candidate set; missing values are not imputed.")

    candidate_ids = sorted(candidate_sets[0])
    if not candidate_ids:
        raise ValueError("Selected objectives contain no candidates.")
    objective_by_candidate: dict[str, list[float]] = {candidate_id: [] for candidate_id in candidate_ids}
    values_by_candidate: dict[str, dict[str, dict]] = {candidate_id: {} for candidate_id in candidate_ids}
    objectives = []
    for group in selected:
        objective_id = group["group_id"]
        objectives.append({key: group[key] for key in ("group_id", "endpoint", "assay_context", "evidence_class", "normalized_unit", "direction")})
        by_candidate = {item["candidate_id"]: item for item in group["candidates"]}
        for candidate_id in candidate_ids:
            candidate = by_candidate[candidate_id]
            raw_value = float(candidate["median"])
            objective_by_candidate[candidate_id].append(raw_value if group["direction"] == "max" else -raw_value)
            values_by_candidate[candidate_id][objective_id] = {
                "median": raw_value,
                "unit": group["normalized_unit"],
                "replicate_count": candidate["replicate_count"],
                "source_references": candidate["source_references"],
            }

    # Deb's non-dominated sorting: O(M*N^2), bounded by 10 objectives and 500 candidates.
    count = len(candidate_ids)
    dominates: list[list[int]] = [[] for _ in range(count)]
    dominated_by_count = [0] * count
    def dominates_vector(left: list[float], right: list[float]) -> bool:
        return all(a >= b for a, b in zip(left, right)) and any(a > b for a, b in zip(left, right))
    for left in range(count):
        for right in range(left + 1, count):
            if dominates_vector(objective_by_candidate[candidate_ids[left]], objective_by_candidate[candidate_ids[right]]):
                dominates[left].append(right)
                dominated_by_count[right] += 1
            elif dominates_vector(objective_by_candidate[candidate_ids[right]], objective_by_candidate[candidate_ids[left]]):
                dominates[right].append(left)
                dominated_by_count[left] += 1
    current = [index for index, dominated_count in enumerate(dominated_by_count) if dominated_count == 0]
    fronts: list[list[int]] = []
    layer = [0] * count
    rank = 1
    while current:
        fronts.append(current)
        next_front = []
        for index in current:
            layer[index] = rank
            for dominated_index in dominates[index]:
                dominated_by_count[dominated_index] -= 1
                if dominated_by_count[dominated_index] == 0:
                    next_front.append(dominated_index)
        current = next_front
        rank += 1
    ranked_candidates = [{
        "candidate_id": candidate_ids[index],
        "pareto_layer": layer[index],
        "objective_values": values_by_candidate[candidate_ids[index]],
    } for index in range(count)]
    ranked_candidates.sort(key=lambda item: (item["pareto_layer"], item["candidate_id"]))
    return {
        "method": "Deb non-dominated sorting on user-selected objective medians",
        "evidence_class": next(iter(evidence_classes)),
        "objectives": objectives,
        "candidate_count": count,
        "pareto_fronts": [[candidate_ids[index] for index in front] for front in fronts],
        "candidates": ranked_candidates,
        "limitations": [
            "Objective dimensions remain separate; potency endpoints are not averaged or converted into one universal score.",
            "Assay contexts are reported per objective and require researcher review for scientific compatibility.",
            "Complete-case ranking excludes candidates missing any selected objective; no values are imputed.",
            "Pareto layers do not establish experimental validity, target engagement, efficacy, safety, or clinical value.",
        ],
    }
