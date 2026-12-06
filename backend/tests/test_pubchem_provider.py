from pathlib import Path
import shutil
from types import SimpleNamespace

import pytest
import requests
from fastapi import HTTPException

from app.routers import pubchem
from app.services import files as file_service
from app.services import converter


class FakeResponse:
    def __init__(self, *, status_code: int = 200, payload=None, text: str = "", headers=None, chunks=None) -> None:
        self.status_code = status_code
        self.payload = payload
        self.text = text
        self.headers = headers or {}
        self.chunks = chunks
        self.closed = False

    def iter_content(self, chunk_size: int):
        data_chunks = self.chunks if self.chunks is not None else [self.text.encode("utf-8")]
        for chunk in data_chunks:
            if isinstance(chunk, Exception):
                raise chunk
            for offset in range(0, len(chunk), chunk_size):
                yield chunk[offset : offset + chunk_size]

    def close(self) -> None:
        self.closed = True

    def json(self):
        if isinstance(self.payload, Exception):
            raise self.payload
        return self.payload


def test_compound_search_encodes_path_and_preserves_source(monkeypatch) -> None:
    responses = [
        FakeResponse(payload={"IdentifierList": {"CID": [2244]}}),
        FakeResponse(payload={"PropertyTable": {"Properties": [{
            "IUPACName": "2-acetoxybenzoic acid",
            "MolecularFormula": "C9H8O4",
            "MolecularWeight": 180.16,
            "CanonicalSMILES": "CC(=O)Oc1ccccc1C(=O)O",
        }]}}),
    ]
    urls = []

    def fake_get(url: str, *, timeout: int):
        urls.append((url, timeout))
        return responses.pop(0)

    monkeypatch.setattr(pubchem.requests, "get", fake_get)
    result = pubchem.search_compound(" aspirin/test ")

    assert "%2F" in urls[0][0]
    assert urls[0][1] == 15
    assert result["cid"] == 2244
    assert result["source"] == "PubChem"
    assert result["source_url"].endswith("/2244")


def test_compound_search_accepts_current_pubchem_connectivity_payload(monkeypatch) -> None:
    responses = [
        FakeResponse(payload={"IdentifierList": {"CID": [969516]}}),
        FakeResponse(payload={"PropertyTable": {"Properties": [{
            "CID": 969516,
            "MolecularFormula": "C21H20O6",
            "MolecularWeight": "368.4",
            "ConnectivitySMILES": "COC1=C(C=CC(=C1)C=CC(=O)CC(=O)C=CC2=CC(=C(C=C2)O)OC)O",
        }]}}),
    ]
    urls = []
    monkeypatch.setattr(pubchem.requests, "get", lambda url, **_kwargs: urls.append(url) or responses.pop(0))

    result = pubchem.search_compound("Curcumin")

    assert result["cid"] == 969516
    assert result["molecular_formula"] == "C21H20O6"
    assert result["molecular_weight"] == pytest.approx(368.4)
    assert isinstance(result["molecular_weight"], float)
    assert result["canonical_smiles"].startswith("COC1=")
    assert result["connectivity_smiles"] == result["canonical_smiles"]
    assert result["isomeric_smiles"] is None
    assert result["smiles_representation"] == "connectivity_only"
    assert "/property/MolecularFormula,MolecularWeight,SMILES,ConnectivitySMILES,IUPACName/JSON" in urls[1]


def test_compound_search_preserves_current_stereochemical_smiles(monkeypatch) -> None:
    stereochemical = "COC1=C(C=CC(=C1)/C=C/C(=O)CC(=O)/C=C/C2=CC(=C(C=C2)O)OC)O"
    connectivity = "COC1=C(C=CC(=C1)C=CC(=O)CC(=O)C=CC2=CC(=C(C=C2)O)OC)O"
    responses = [
        FakeResponse(payload={"IdentifierList": {"CID": [969516]}}),
        FakeResponse(payload={"PropertyTable": {"Properties": [{
            "CID": 969516, "MolecularWeight": "368.4", "SMILES": stereochemical,
            "ConnectivitySMILES": connectivity,
        }]}}),
    ]
    monkeypatch.setattr(pubchem.requests, "get", lambda *_args, **_kwargs: responses.pop(0))

    result = pubchem.search_compound("Curcumin")

    assert result["canonical_smiles"] == stereochemical
    assert result["isomeric_smiles"] == stereochemical
    assert result["connectivity_smiles"] == connectivity
    assert result["smiles_source_field"] == "SMILES"
    assert result["stereochemistry_available"] is True


@pytest.mark.parametrize(
    ("field", "expected_representation"),
    [
        ("SMILES", "stereochemical"),
        ("IsomericSMILES", "stereochemical"),
        ("ConnectivitySMILES", "connectivity_only"),
        ("CanonicalSMILES", "connectivity_only"),
    ],
)
def test_compound_search_accepts_current_and_legacy_smiles_fields(monkeypatch, field, expected_representation):
    responses = [
        FakeResponse(payload={"IdentifierList": {"CID": [2244]}}),
        FakeResponse(payload={"PropertyTable": {"Properties": [{field: "C[C@H](O)F"}]}}),
    ]
    monkeypatch.setattr(pubchem.requests, "get", lambda *_args, **_kwargs: responses.pop(0))

    result = pubchem.search_compound("example")

    assert result["canonical_smiles"] == "C[C@H](O)F"
    assert result["smiles_representation"] == expected_representation
    assert result["stereochemistry_available"] is (expected_representation == "stereochemical")


@pytest.mark.parametrize("value", [True, "", "  ", "not-a-number", "NaN", "Infinity", "-Infinity", "0", "-1", "1000001", [], {}])
def test_compound_search_rejects_invalid_molecular_weight_strings_and_types(monkeypatch, value):
    responses = [
        FakeResponse(payload={"IdentifierList": {"CID": [2244]}}),
        FakeResponse(payload={"PropertyTable": {"Properties": [{"MolecularWeight": value, "SMILES": "CCO"}]}}),
    ]
    monkeypatch.setattr(pubchem.requests, "get", lambda *_args, **_kwargs: responses.pop(0))
    with pytest.raises(HTTPException) as error:
        pubchem.search_compound("ethanol")
    assert error.value.status_code == 502


def test_compound_search_rejects_malformed_alternate_smiles_even_when_other_field_is_valid(monkeypatch):
    responses = [
        FakeResponse(payload={"IdentifierList": {"CID": [2244]}}),
        FakeResponse(payload={"PropertyTable": {"Properties": [{"SMILES": "CCO", "IsomericSMILES": ["CCO"]}]}}),
    ]
    monkeypatch.setattr(pubchem.requests, "get", lambda *_args, **_kwargs: responses.pop(0))
    with pytest.raises(HTTPException) as error:
        pubchem.search_compound("ethanol")
    assert error.value.status_code == 502
    assert error.value.detail == "PubChem returned an invalid property response"


def test_compound_search_rejects_property_cid_mismatch(monkeypatch):
    responses = [
        FakeResponse(payload={"IdentifierList": {"CID": [2244]}}),
        FakeResponse(payload={"PropertyTable": {"Properties": [{"CID": 702, "SMILES": "CCO"}]}}),
    ]
    monkeypatch.setattr(pubchem.requests, "get", lambda *_args, **_kwargs: responses.pop(0))
    with pytest.raises(HTTPException) as error:
        pubchem.search_compound("ethanol")
    assert error.value.status_code == 502
    assert error.value.detail == "PubChem returned a mismatched compound identifier"


def test_compound_search_reports_rate_limiting(monkeypatch):
    monkeypatch.setattr(pubchem.requests, "get", lambda *_args, **_kwargs: FakeResponse(status_code=429))
    with pytest.raises(HTTPException) as error:
        pubchem.search_compound("ethanol")
    assert error.value.status_code == 429
    assert error.value.detail == "PubChem rate limit reached"


def test_compound_search_sanitizes_connection_failures(monkeypatch):
    monkeypatch.setattr(pubchem.requests, "get", lambda *_args, **_kwargs: (_ for _ in ()).throw(requests.ConnectionError("private host details")))
    monkeypatch.setattr(pubchem.time, "sleep", lambda _delay: None)
    with pytest.raises(HTTPException) as error:
        pubchem.search_compound("ethanol")
    assert error.value.status_code == 502
    assert error.value.detail == "PubChem connection failed"
    assert "private host" not in error.value.detail


def test_compound_search_classifies_missing_structure_as_unsupported_identity(monkeypatch):
    responses = [
        FakeResponse(payload={"IdentifierList": {"CID": [2244]}}),
        FakeResponse(payload={"PropertyTable": {"Properties": [{"CID": 2244, "MolecularFormula": "C2H6O"}]}}),
    ]
    monkeypatch.setattr(pubchem.requests, "get", lambda *_args, **_kwargs: responses.pop(0))
    with pytest.raises(HTTPException) as error:
        pubchem.search_compound("ethanol")
    assert error.value.status_code == 502
    assert error.value.detail == "PubChem returned unsupported chemical identity data"


def test_pubchem_get_retries_transient_server_failure(monkeypatch) -> None:
    responses = [FakeResponse(status_code=503), FakeResponse(payload={"ok": True})]
    calls = []
    monkeypatch.setattr(pubchem.requests, "get", lambda *_args, **_kwargs: calls.append(True) or responses.pop(0))
    monkeypatch.setattr(pubchem.time, "sleep", lambda _delay: None)

    response = pubchem._get_provider_response("https://provider.test/record", timeout=3, not_found_detail="missing")

    assert len(calls) == 2
    assert response.json() == {"ok": True}


def test_compound_search_provider_timeout_is_generic(monkeypatch) -> None:
    def timeout(*_args, **_kwargs):
        raise requests.Timeout("private host and connection details")

    monkeypatch.setattr(pubchem.requests, "get", timeout)
    with pytest.raises(HTTPException) as error:
        pubchem.search_compound("aspirin")
    assert error.value.status_code == 504
    assert "private host" not in error.value.detail


def test_compound_search_rejects_malformed_provider_json(monkeypatch) -> None:
    monkeypatch.setattr(
        pubchem.requests,
        "get",
        lambda *_args, **_kwargs: FakeResponse(payload=ValueError("invalid response")),
    )
    with pytest.raises(HTTPException) as error:
        pubchem.search_compound("aspirin")
    assert error.value.status_code == 502


@pytest.mark.parametrize("cid", [True, 1.5, "1.5", -1])
def test_compound_search_rejects_invalid_provider_cid(monkeypatch, cid) -> None:
    monkeypatch.setattr(
        pubchem.requests,
        "get",
        lambda *_args, **_kwargs: FakeResponse(payload={"IdentifierList": {"CID": [cid]}}),
    )

    with pytest.raises(HTTPException) as error:
        pubchem.search_compound("aspirin")

    assert error.value.status_code == 502


@pytest.mark.parametrize(
    "properties",
    [
        [{"IUPACName": {"unexpected": "object"}}],
        [{"MolecularFormula": "C" * 201}],
        [{"CanonicalSMILES": "C" * 4001}],
        [{"CanonicalSMILES": ["CCO"]}],
        [{"MolecularWeight": True}],
        [{"MolecularWeight": float("nan")}],
        [{"MolecularWeight": 10**1000}],
        [{"MolecularWeight": 0}],
        [{"MolecularWeight": 1_000_001}],
    ],
)
def test_compound_search_rejects_invalid_property_fields(monkeypatch, properties) -> None:
    responses = [
        FakeResponse(payload={"IdentifierList": {"CID": [2244]}}),
        FakeResponse(payload={"PropertyTable": {"Properties": properties}}),
    ]
    monkeypatch.setattr(pubchem.requests, "get", lambda *_args, **_kwargs: responses.pop(0))

    with pytest.raises(HTTPException) as error:
        pubchem.search_compound("aspirin")

    assert error.value.status_code == 502
    assert error.value.detail == "PubChem returned an invalid property response"


def test_download_sdf_validates_cid_and_writes_to_configured_storage(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(pubchem, "get_settings", lambda: SimpleNamespace(storage_dir=tmp_path))
    user = SimpleNamespace(id=1234)
    with pytest.raises(HTTPException) as invalid_cid:
        pubchem.download_sdf(0, user=user)
    assert invalid_cid.value.status_code == 400

    sdf = "Ethanol\n  PubChem\n\n  1  0  0  0  0  0            999 V2000\n$$$$\n"
    monkeypatch.setattr(
        pubchem.requests,
        "get",
        lambda *_args, **_kwargs: FakeResponse(text=sdf),
    )
    result = pubchem.download_sdf(702, user=user)
    output = tmp_path / "users" / "1234" / "compounds" / "compound_702.sdf"
    assert output.read_text(encoding="utf-8") == sdf
    assert result["file_url"] == "/compound/files/702/sdf"
    assert "file_path" not in result
    assert result["source"] == "PubChem"


def test_download_sdf_rejects_malformed_provider_text(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(pubchem, "get_settings", lambda: SimpleNamespace(storage_dir=tmp_path))
    monkeypatch.setattr(
        pubchem.requests,
        "get",
        lambda *_args, **_kwargs: FakeResponse(text="not an SDF"),
    )
    with pytest.raises(HTTPException) as error:
        pubchem.download_sdf(702, user=SimpleNamespace(id=1234))
    assert error.value.status_code == 502
    assert list(tmp_path.iterdir()) == []


def test_download_sdf_rejects_oversized_stream_before_writing(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(pubchem, "get_settings", lambda: SimpleNamespace(storage_dir=tmp_path))
    monkeypatch.setattr(pubchem, "MAX_PUBCHEM_SDF_BYTES", 4)
    response = FakeResponse(chunks=[b"1234", b"5"])
    monkeypatch.setattr(pubchem.requests, "get", lambda *_args, **_kwargs: response)

    with pytest.raises(HTTPException) as error:
        pubchem.download_sdf(702, user=SimpleNamespace(id=1234))

    assert error.value.status_code == 502
    assert error.value.detail == "PubChem structure exceeded the permitted size"
    assert response.closed
    assert list(tmp_path.iterdir()) == []


def test_download_sdf_rejects_oversized_content_length_without_reading(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(pubchem, "get_settings", lambda: SimpleNamespace(storage_dir=tmp_path))
    monkeypatch.setattr(pubchem, "MAX_PUBCHEM_SDF_BYTES", 4)
    response = FakeResponse(text="valid but not read", headers={"Content-Length": "5"})
    monkeypatch.setattr(pubchem.requests, "get", lambda *_args, **_kwargs: response)

    with pytest.raises(HTTPException) as error:
        pubchem.download_sdf(702, user=SimpleNamespace(id=1234))

    assert error.value.status_code == 502
    assert error.value.detail == "PubChem structure exceeded the permitted size"
    assert response.closed
    assert list(tmp_path.iterdir()) == []


def test_download_sdf_midstream_timeout_returns_generic_error_without_partial_file(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(pubchem, "get_settings", lambda: SimpleNamespace(storage_dir=tmp_path))
    response = FakeResponse(chunks=[b"partial SDF", requests.Timeout("private transport detail")])
    monkeypatch.setattr(pubchem.requests, "get", lambda *_args, **_kwargs: response)

    with pytest.raises(HTTPException) as error:
        pubchem.download_sdf(702, user=SimpleNamespace(id=1234))

    assert error.value.status_code == 502
    assert error.value.detail == "PubChem structure download failed"
    assert "private transport detail" not in error.value.detail
    assert response.closed
    assert list(tmp_path.iterdir()) == []


def test_pdbqt_conversion_hides_provider_and_converter_details(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(pubchem, "get_settings", lambda: SimpleNamespace(storage_dir=tmp_path))
    user = SimpleNamespace(id=1234)
    with pytest.raises(HTTPException) as missing:
        pubchem.convert_compound_to_pdbqt(702, user=user)
    assert missing.value.status_code == 404

    sdf_path = tmp_path / "users" / "1234" / "compounds" / "compound_702.sdf"
    sdf_path.parent.mkdir(parents=True)
    sdf_path.write_text("SDF", encoding="utf-8")
    def conversion_failure(_path: str) -> str:
        raise RuntimeError("private process output")

    monkeypatch.setattr(pubchem, "sdf_to_pdbqt", conversion_failure)
    with pytest.raises(HTTPException) as failure:
        pubchem.convert_compound_to_pdbqt(702, user=user)
    assert failure.value.status_code == 422
    assert "private process output" not in failure.value.detail


def test_compound_files_are_scoped_to_the_requesting_user(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(pubchem, "get_settings", lambda: SimpleNamespace(storage_dir=tmp_path))
    monkeypatch.setattr(file_service, "get_settings", lambda: SimpleNamespace(storage_dir=tmp_path))
    user_file = tmp_path / "users" / "10" / "compounds" / "compound_702.sdf"
    user_file.parent.mkdir(parents=True)
    user_file.write_text("private per-user test structure", encoding="utf-8")

    response = pubchem.get_compound_file(702, "sdf", user=SimpleNamespace(id=10))
    assert Path(response.path) == user_file
    with pytest.raises(HTTPException) as other_user:
        pubchem.get_compound_file(702, "sdf", user=SimpleNamespace(id=11))
    assert other_user.value.status_code == 404


def test_pubchem_download_convert_and_owner_file_retrieval_workflow(monkeypatch, tmp_path: Path) -> None:
    if shutil.which("obabel") is None:
        pytest.skip("Open Babel executable is unavailable")
    monkeypatch.setattr(pubchem, "get_settings", lambda: SimpleNamespace(storage_dir=tmp_path))
    monkeypatch.setattr(file_service, "get_settings", lambda: SimpleNamespace(storage_dir=tmp_path))
    sdf = """ethanol
MoliDock integration fixture

  3  2  0  0  0  0  0  0  0  0999 V2000
    0.0000    0.0000    0.0000 C   0  0  0  0  0  0  0  0  0  0  0  0
    1.5000    0.0000    0.0000 C   0  0  0  0  0  0  0  0  0  0  0  0
    3.0000    0.0000    0.0000 O   0  0  0  0  0  0  0  0  0  0  0  0
  1  2  1  0  0  0  0
  2  3  1  0  0  0  0
M  END
$$$$
"""
    monkeypatch.setattr(
        pubchem.requests,
        "get",
        lambda *_args, **_kwargs: FakeResponse(text=sdf),
    )
    user = SimpleNamespace(id=314)

    download_result = pubchem.download_sdf(702, user=user)
    convert_result = pubchem.convert_compound_to_pdbqt(702, user=user)
    file_response = pubchem.get_compound_file(702, "pdbqt", user=user)
    output = Path(file_response.path)
    converter.validate_ligand_pdbqt(output)

    assert download_result["file_url"] == "/compound/files/702/sdf"
    assert convert_result["file_url"] == "/compound/files/702/pdbqt"
    assert output.parent == tmp_path / "users" / "314" / "compounds"
    assert len([line for line in output.read_text(encoding="utf-8").splitlines() if line.startswith(("ATOM", "HETATM"))]) >= 3
