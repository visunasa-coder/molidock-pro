import shutil

import pytest

from app.services.openbabel_identity import OpenBabelIdentityError, analyze_smiles_identity


@pytest.mark.skipif(shutil.which("obabel") is None, reason="Open Babel executable is unavailable")
def test_openbabel_identity_executes_real_ethanol_normalization():
    result = analyze_smiles_identity("CCO")

    assert result["canonical_smiles"] == "CCO"
    assert result["formula"] == "C2H6O"
    assert result["molecular_weight_g_mol"] == pytest.approx(46.0684, abs=0.0001)
    assert result["inchikey"] == "LFQSCWFLJHTTHZ-UHFFFAOYSA-N"
    assert result["method"]["software"].startswith("Open Babel 3.1.1")
    assert "not calculate logP" in result["method"]["limitations"]


def test_openbabel_identity_rejects_control_characters_before_execution():
    with pytest.raises(ValueError, match="control characters"):
        analyze_smiles_identity("CCO\nC")


def test_openbabel_identity_rejects_oversized_input_before_execution():
    with pytest.raises(ValueError, match="4000-character limit"):
        analyze_smiles_identity("C" * 4001)


@pytest.mark.skipif(shutil.which("obabel") is None, reason="Open Babel executable is unavailable")
def test_openbabel_identity_rejects_invalid_ring_closure():
    with pytest.raises(ValueError, match="did not return exactly one"):
        analyze_smiles_identity("C1CC")


def test_openbabel_identity_reports_missing_engine_as_blocked(monkeypatch):
    from app.services import openbabel_identity

    monkeypatch.setattr(openbabel_identity, "_run_obabel", lambda *_args, **_kwargs: (_ for _ in ()).throw(FileNotFoundError()))
    openbabel_identity._version.cache_clear()
    with pytest.raises(OpenBabelIdentityError, match="could not be started") as error:
        analyze_smiles_identity("CCO")
    assert error.value.unavailable is True
