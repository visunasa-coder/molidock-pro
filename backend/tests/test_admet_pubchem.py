import requests
import pytest
from fastapi import HTTPException
from types import SimpleNamespace

from app.routers import admet


class FakeResponse:
    def __init__(self, payload: dict, status_code: int = 200) -> None:
        self.payload = payload
        self.status_code = status_code

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise requests.HTTPError("provider detail should not be returned")

    def json(self) -> dict:
        return self.payload


def test_compound_name_is_encoded_and_pubchem_structure_is_passed_to_admet(monkeypatch) -> None:
    responses = [
        FakeResponse({"IdentifierList": {"CID": [2244]}}),
        FakeResponse({"PropertyTable": {"Properties": [{"CanonicalSMILES": "CC(=O)Oc1ccccc1C(=O)O"}]}}),
    ]
    calls = []
    monkeypatch.setattr(admet.requests, "get", lambda url, timeout: (calls.append((url, timeout)), responses.pop(0))[1])
    expected = object()
    observed = []
    monkeypatch.setattr(admet, "predict_admet", lambda smiles: (observed.append(smiles), expected)[1])

    result = admet.admet_by_compound_name("aspirin/extra", SimpleNamespace())

    assert result is expected
    assert observed == ["CC(=O)Oc1ccccc1C(=O)O"]
    assert "/aspirin%2Fextra/cids/JSON" in calls[0][0]
    assert all(timeout == 20 for _, timeout in calls)


def test_pubchem_provider_failure_returns_generic_bad_gateway(monkeypatch) -> None:
    def fail(*_args, **_kwargs):
        raise requests.Timeout("private provider response")

    monkeypatch.setattr(admet.requests, "get", fail)
    with pytest.raises(HTTPException) as error:
        admet.admet_by_compound_name("aspirin", SimpleNamespace())
    assert error.value.status_code == 502
    assert error.value.detail == "PubChem request failed"


def test_compound_without_pubchem_record_returns_not_found(monkeypatch) -> None:
    monkeypatch.setattr(admet.requests, "get", lambda *_args, **_kwargs: FakeResponse({}, status_code=404))
    with pytest.raises(HTTPException) as error:
        admet.admet_by_compound_name("unknown", SimpleNamespace())
    assert error.value.status_code == 404


@pytest.mark.parametrize("structure", [None, 123, {"bad": "structure"}])
def test_pubchem_non_string_structure_returns_generic_bad_gateway(monkeypatch, structure) -> None:
    responses = [
        FakeResponse({"IdentifierList": {"CID": [1]}}),
        FakeResponse({"PropertyTable": {"Properties": [{"CanonicalSMILES": structure}]}}),
    ]
    monkeypatch.setattr(admet.requests, "get", lambda *_args, **_kwargs: responses.pop(0))
    monkeypatch.setattr(admet, "predict_admet", lambda *_args: pytest.fail("invalid provider data reached RDKit"))

    with pytest.raises(HTTPException) as error:
        admet.admet_by_compound_name("example", SimpleNamespace())

    assert error.value.status_code == 502
    assert error.value.detail == "PubChem did not return a usable SMILES structure"


def test_pubchem_overlong_structure_is_rejected_before_rdkit(monkeypatch) -> None:
    responses = [
        FakeResponse({"IdentifierList": {"CID": [1]}}),
        FakeResponse({"PropertyTable": {"Properties": [{"CanonicalSMILES": "C" * 4001}]}}),
    ]
    monkeypatch.setattr(admet.requests, "get", lambda *_args, **_kwargs: responses.pop(0))
    monkeypatch.setattr(admet, "predict_admet", lambda *_args: pytest.fail("oversized structure reached RDKit"))

    with pytest.raises(HTTPException) as error:
        admet.admet_by_compound_name("example", SimpleNamespace())

    assert error.value.status_code == 422


def test_pubchem_current_response_prefers_stereochemical_smiles_and_checks_cid(monkeypatch) -> None:
    stereo = "COC1=C(C=CC(=C1)/C=C/C(=O)CC(=O)/C=C/C2=CC(=C(C=C2)O)OC)O"
    connectivity = "COC1=C(C=CC(=C1)C=CC(=O)CC(=O)C=CC2=CC(=C(C=C2)O)OC)O"
    responses = [
        FakeResponse({"IdentifierList": {"CID": [969516]}}),
        FakeResponse({"PropertyTable": {"Properties": [{"CID": 969516, "SMILES": stereo, "ConnectivitySMILES": connectivity}]}}),
    ]
    calls = []
    monkeypatch.setattr(admet.requests, "get", lambda url, timeout: (calls.append(url), responses.pop(0))[1])
    observed = []
    monkeypatch.setattr(admet, "predict_admet", lambda smiles: observed.append(smiles) or {"ok": True})

    result = admet.admet_by_compound_name("Curcumin", SimpleNamespace())

    assert result == {"ok": True}
    assert observed == [stereo]
    assert "/property/SMILES,ConnectivitySMILES/JSON" in calls[1]


def test_pubchem_admet_rejects_mismatched_property_cid(monkeypatch) -> None:
    responses = [
        FakeResponse({"IdentifierList": {"CID": [969516]}}),
        FakeResponse({"PropertyTable": {"Properties": [{"CID": 2244, "SMILES": "CCO"}]}}),
    ]
    monkeypatch.setattr(admet.requests, "get", lambda *_args, **_kwargs: responses.pop(0))
    monkeypatch.setattr(admet, "predict_admet", lambda *_args: pytest.fail("mismatched CID reached ADMET"))
    with pytest.raises(HTTPException) as error:
        admet.admet_by_compound_name("Curcumin", SimpleNamespace())
    assert error.value.status_code == 502
    assert error.value.detail == "PubChem returned a mismatched compound identifier"
