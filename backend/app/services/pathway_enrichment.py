"""Bounded over-representation analysis for researcher-supplied gene sets."""

from __future__ import annotations

import math

from fastapi import HTTPException

MAX_UNIVERSE = 5_000
MAX_QUERY_GENES = 1_000
MAX_GENE_SETS = 200
MAX_TOTAL_SET_MEMBERS = 20_000


def _log_choose(n: int, k: int) -> float:
    if k < 0 or k > n:
        return float("-inf")
    return math.lgamma(n + 1) - math.lgamma(k + 1) - math.lgamma(n - k + 1)


def _hypergeometric_survival(population: int, successes: int, draws: int, observed: int) -> float:
    upper = min(successes, draws)
    denominator = _log_choose(population, draws)
    log_probabilities = [
        _log_choose(successes, value) + _log_choose(population - successes, draws - value) - denominator
        for value in range(observed, upper + 1)
    ]
    if not log_probabilities:
        return 1.0
    largest = max(log_probabilities)
    probability = math.exp(largest) * sum(math.exp(value - largest) for value in log_probabilities)
    return min(1.0, max(0.0, probability))


def _benjamini_hochberg(rows: list[dict]) -> None:
    ordered = sorted(range(len(rows)), key=lambda index: rows[index]["p_value"])
    running = 1.0
    count = len(ordered)
    for rank_index in range(count - 1, -1, -1):
        index = ordered[rank_index]
        rank = rank_index + 1
        running = min(running, rows[index]["p_value"] * count / rank)
        rows[index]["q_value_bh"] = round(min(1.0, running), 8)


def analyze_gene_set_enrichment(selected_genes: list[str], universe: list[str], gene_sets: dict[str, list[str]]) -> dict:
    if not 1 <= len(selected_genes) <= MAX_QUERY_GENES:
        raise HTTPException(status_code=422, detail=f"Provide 1–{MAX_QUERY_GENES} selected genes.")
    if not len(universe) <= MAX_UNIVERSE or len(universe) < 3:
        raise HTTPException(status_code=422, detail=f"Universe must contain 3–{MAX_UNIVERSE} identifiers.")
    if len(set(selected_genes)) != len(selected_genes) or len(set(universe)) != len(universe):
        raise HTTPException(status_code=422, detail="Selected genes and universe identifiers must be unique.")
    if not 1 <= len(gene_sets) <= MAX_GENE_SETS:
        raise HTTPException(status_code=422, detail=f"Provide 1–{MAX_GENE_SETS} gene sets.")
    if any(not isinstance(name, str) or not name.strip() or len(name) > 120 for name in gene_sets):
        raise HTTPException(status_code=422, detail="Gene-set names must be non-empty and at most 120 characters.")
    if any(not isinstance(members, list) or len(members) > MAX_UNIVERSE for members in gene_sets.values()):
        raise HTTPException(status_code=422, detail="Each gene set must be a bounded list of identifiers.")
    if sum(len(members) for members in gene_sets.values()) > MAX_TOTAL_SET_MEMBERS:
        raise HTTPException(status_code=413, detail="Total gene-set membership exceeds the analysis limit.")
    if any(len(set(members)) != len(members) for members in gene_sets.values()):
        raise HTTPException(status_code=422, detail="Gene-set identifiers must be unique within each set.")

    universe_set = set(universe)
    selected = set(selected_genes)
    outside = selected - universe_set
    if outside:
        raise HTTPException(status_code=422, detail="Every selected gene must occur in the declared analysis universe.")
    rows = []
    for name, members in gene_sets.items():
        eligible = set(members) & universe_set
        overlap = selected & eligible
        if not eligible or not overlap:
            continue
        rows.append({
            "gene_set": name,
            "universe_size": len(universe_set),
            "selected_gene_count": len(selected),
            "gene_set_size_in_universe": len(eligible),
            "overlap_count": len(overlap),
            "overlapping_identifiers": sorted(overlap),
            "p_value": _hypergeometric_survival(len(universe_set), len(eligible), len(selected), len(overlap)),
        })
    _benjamini_hochberg(rows)
    rows.sort(key=lambda row: (row["q_value_bh"], row["p_value"], row["gene_set"]))
    return {
        "method": "One-sided hypergeometric over-representation test with Benjamini–Hochberg correction",
        "universe_size": len(universe_set),
        "selected_gene_count": len(selected),
        "tested_gene_set_count": len(rows),
        "results": rows,
        "provenance": "Gene sets and universe were supplied by the researcher; no external pathway database was queried.",
        "limitations": "Exploratory enrichment is sensitive to identifier mapping and the chosen background universe; it does not establish causality, pathway activation, or therapeutic suitability.",
    }
