import pytest
from fastapi import HTTPException

from app.services.pathway_enrichment import analyze_gene_set_enrichment


def test_hypergeometric_enrichment_and_bh_use_supplied_universe():
    result = analyze_gene_set_enrichment(
        ["G1", "G2", "G3"],
        ["G1", "G2", "G3", "G4", "G5", "G6", "G7", "G8"],
        {"set A": ["G1", "G2", "G3", "G4"], "set B": ["G5", "G6"]},
    )
    assert result["tested_gene_set_count"] == 1
    assert result["results"][0]["p_value"] == pytest.approx(1 / 14)
    assert result["results"][0]["q_value_bh"] == pytest.approx(1 / 14)
    assert result["results"][0]["overlapping_identifiers"] == ["G1", "G2", "G3"]
    assert "supplied by the researcher" in result["provenance"]


def test_enrichment_requires_unique_identifiers_and_selected_genes_in_background():
    with pytest.raises(HTTPException) as duplicate:
        analyze_gene_set_enrichment(["G1", "G1"], ["G1", "G2", "G3"], {"set": ["G1"]})
    assert duplicate.value.status_code == 422

    with pytest.raises(HTTPException) as outside:
        analyze_gene_set_enrichment(["G4"], ["G1", "G2", "G3"], {"set": ["G1"]})
    assert outside.value.status_code == 422
