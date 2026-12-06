from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from requests import Timeout

from app.routers import auto


def test_auto_provider_error_hides_transport_and_credential_details(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(auto, "get_settings", lambda: SimpleNamespace(storage_dir=tmp_path))

    def fail_request(*_args, **_kwargs):
        raise Timeout("provider URL contained api_key=SECRET_TEST_KEY")

    monkeypatch.setattr(auto.requests, "get", fail_request)
    with pytest.raises(HTTPException) as error:
        auto._prepare_auto_inputs(protein="kinase", compound="aspirin")

    assert error.value.status_code == 502
    assert error.value.detail == "An external compound or protein provider request failed."
    assert "SECRET_TEST_KEY" not in error.value.detail
    assert list((tmp_path / "auto-prep").iterdir()) == []


def test_auto_preparation_uses_unique_workspace_for_shared_provider_records(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(auto, "get_settings", lambda: SimpleNamespace(storage_dir=tmp_path))

    class Response:
        status_code = 200
        text = ""

        def __init__(self, payload=None, text=""):
            self.payload = payload or {}
            self.text = text

        def raise_for_status(self):
            return None

        def json(self):
            return self.payload

    def get(url, **_kwargs):
        if url.endswith("/cids/JSON"):
            return Response({"IdentifierList": {"CID": [702]}})
        if "/SDF?" in url:
            return Response(text="compound\n$$$$\n")
        return Response(text="ATOM      1  CA  GLY A   1       0.000   0.000   0.000  1.00 20.00           C\n")

    monkeypatch.setattr(auto.requests, "get", get)
    monkeypatch.setattr(
        auto.requests,
        "post",
        lambda *_args, **_kwargs: Response({"result_set": [{"identifier": "1ABC"}]}),
    )

    def convert(source, suffix):
        output = Path(source).with_suffix(suffix)
        output.write_text("converted structure", encoding="utf-8")
        return str(output)

    monkeypatch.setattr(auto, "sdf_to_pdbqt", lambda source: convert(source, ".pdbqt"))
    monkeypatch.setattr(auto, "pdb_to_pdbqt", lambda source: convert(source, ".pdbqt"))
    monkeypatch.setattr(
        auto,
        "predict_grid_from_pdb",
        lambda _path: {"center_x": 0, "center_y": 0, "center_z": 0, "size_x": 20, "size_y": 20, "size_z": 20},
    )

    first = auto._prepare_auto_inputs(protein="kinase", compound="aspirin")
    second = auto._prepare_auto_inputs(protein="kinase", compound="aspirin")

    assert first["compound"]["source"] == "PubChem PUG REST"
    assert first["protein"]["source"] == "RCSB PDB Search and File Services"
    assert first["workspace"] != second["workspace"]
    assert first["compound"]["sdf_path"] != second["compound"]["sdf_path"]
    assert first["protein"]["receptor_pdbqt"] != second["protein"]["receptor_pdbqt"]
    assert Path(first["protein"]["receptor_pdbqt"]).is_file()
    assert Path(second["protein"]["receptor_pdbqt"]).is_file()


def test_auto_prepare_response_does_not_expose_server_paths(monkeypatch) -> None:
    from types import SimpleNamespace

    monkeypatch.setattr(
        auto,
        "_prepare_auto_inputs",
        lambda **_kwargs: {
            "message": "prepared",
            "compound": {
                "query": "aspirin",
                "cid": 702,
                "source": "PubChem PUG REST",
                "sdf_path": "C:/private/storage/compound.sdf",
                "ligand_pdbqt": "C:/private/storage/compound.pdbqt",
            },
            "protein": {
                "query": "kinase",
                "pdb_id": "1ABC",
                "source": "RCSB PDB",
                "pdb_path": "C:/private/storage/1ABC.pdb",
                "receptor_pdbqt": "C:/private/storage/1ABC.pdbqt",
            },
            "grid": {"center_x": 0, "center_y": 0, "center_z": 0},
        },
    )

    response = auto.auto_prepare("kinase", "aspirin", user=SimpleNamespace())
    assert response["compound"]["cid"] == 702
    assert response["protein"]["pdb_id"] == "1ABC"
    assert "path" not in str(response).lower()
    assert "C:/private/storage" not in str(response)


def test_auto_preparation_rejects_blank_and_oversized_queries_before_provider_access(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(auto, "get_settings", lambda: SimpleNamespace(storage_dir=tmp_path))
    monkeypatch.setattr(auto.requests, "get", lambda *_args, **_kwargs: pytest.fail("Provider must not be called"))

    for protein, compound in [(" ", "aspirin"), ("kinase", "x" * 201)]:
        with pytest.raises(HTTPException) as error:
            auto._prepare_auto_inputs(protein=protein, compound=compound)
        assert error.value.status_code == 400
    assert not (tmp_path / "auto-prep").exists()


def test_auto_preparation_encodes_compound_and_rejects_untrusted_pdb_id(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(auto, "get_settings", lambda: SimpleNamespace(storage_dir=tmp_path))
    urls = []

    class Response:
        status_code = 200
        text = "valid-looking-provider-payload\n$$$$\n"

        def __init__(self, payload=None):
            self.payload = payload or {}

        def raise_for_status(self):
            return None

        def json(self):
            return self.payload

    def get(url, **_kwargs):
        urls.append(url)
        if url.endswith("/cids/JSON"):
            return Response({"IdentifierList": {"CID": [702]}})
        return Response()

    monkeypatch.setattr(auto.requests, "get", get)
    monkeypatch.setattr(
        auto.requests,
        "post",
        lambda *_args, **_kwargs: Response({"result_set": [{"identifier": "../../outside"}]}),
    )

    def convert(source):
        output = Path(source).with_suffix(".pdbqt")
        output.write_text("converted", encoding="utf-8")
        return str(output)

    monkeypatch.setattr(auto, "sdf_to_pdbqt", convert)
    with pytest.raises(HTTPException) as error:
        auto._prepare_auto_inputs(protein="kinase", compound="aspirin/kinase")

    assert error.value.status_code == 502
    assert "/name/aspirin%2Fkinase/cids/JSON" in urls[0]
    assert list((tmp_path / "auto-prep").iterdir()) == []
