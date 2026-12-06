from pathlib import Path
import shutil
from types import SimpleNamespace

import pytest
import requests
from fastapi import HTTPException

from app.routers import protein
from app.services import files as file_service
from app.services import converter


class FakeResponse:
    def __init__(self, text: str = "", payload: dict | None = None, status_code: int = 200, headers=None, chunks=None) -> None:
        self.text = text
        self.payload = payload or {}
        self.status_code = status_code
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

    def json(self) -> dict:
        return self.payload


def test_pdb_id_is_validated_before_network_or_file_access(monkeypatch, tmp_path: Path) -> None:
    def unexpected(*_args, **_kwargs):
        pytest.fail("Invalid PDB IDs must not make a network request")

    monkeypatch.setattr(protein.requests, "get", unexpected)
    monkeypatch.setattr(protein, "get_settings", lambda: SimpleNamespace(storage_dir=tmp_path))
    with pytest.raises(HTTPException) as error:
        protein.download_pdb("../../outside", user=SimpleNamespace(id=1234))
    assert error.value.status_code == 400
    assert list(tmp_path.iterdir()) == []


def test_pdb_download_uses_configured_storage_and_validates_atom_content(monkeypatch, tmp_path: Path) -> None:
    structure = "HEADER    TEST\nATOM      1  CA  GLY A   1       1.000   2.000   3.000  1.00 20.00           C\nEND\n"
    monkeypatch.setattr(protein.requests, "get", lambda *_args, **_kwargs: FakeResponse(text=structure))
    monkeypatch.setattr(protein, "get_settings", lambda: SimpleNamespace(storage_dir=tmp_path))

    user = SimpleNamespace(id=1234)
    result = protein.download_pdb("1abc", user=user)
    output = tmp_path / "users" / "1234" / "proteins" / "1ABC.pdb"
    assert output.read_text(encoding="utf-8") == structure
    assert result["pdb_id"] == "1ABC"
    assert result["file_url"] == "/protein/files/1ABC/pdb"
    assert "file_path" not in result


def test_pdb_download_rejects_empty_provider_payload(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(protein.requests, "get", lambda *_args, **_kwargs: FakeResponse(text="not a PDB"))
    monkeypatch.setattr(protein, "get_settings", lambda: SimpleNamespace(storage_dir=tmp_path))
    with pytest.raises(HTTPException) as error:
        protein.download_pdb("1ABC", user=SimpleNamespace(id=1234))
    assert error.value.status_code == 502
    assert list(tmp_path.iterdir()) == []


def test_pdb_download_rejects_oversized_stream_before_writing(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(protein, "get_settings", lambda: SimpleNamespace(storage_dir=tmp_path))
    monkeypatch.setattr(protein, "MAX_RCSB_PDB_BYTES", 4)
    response = FakeResponse(chunks=[b"ATOM", b"5"])
    monkeypatch.setattr(protein.requests, "get", lambda *_args, **_kwargs: response)

    with pytest.raises(HTTPException) as error:
        protein.download_pdb("1ABC", user=SimpleNamespace(id=1234))

    assert error.value.status_code == 502
    assert error.value.detail == "RCSB PDB structure exceeded the permitted size"
    assert response.closed
    assert list(tmp_path.iterdir()) == []


def test_pdb_download_rejects_oversized_content_length_without_reading(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(protein, "get_settings", lambda: SimpleNamespace(storage_dir=tmp_path))
    monkeypatch.setattr(protein, "MAX_RCSB_PDB_BYTES", 4)
    response = FakeResponse(text="ATOM", headers={"Content-Length": "5"})
    monkeypatch.setattr(protein.requests, "get", lambda *_args, **_kwargs: response)

    with pytest.raises(HTTPException) as error:
        protein.download_pdb("1ABC", user=SimpleNamespace(id=1234))

    assert error.value.status_code == 502
    assert error.value.detail == "RCSB PDB structure exceeded the permitted size"
    assert response.closed
    assert list(tmp_path.iterdir()) == []


def test_pdb_download_midstream_timeout_returns_generic_error_without_partial_file(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(protein, "get_settings", lambda: SimpleNamespace(storage_dir=tmp_path))
    response = FakeResponse(chunks=[b"ATOM", requests.Timeout("private transport detail")])
    monkeypatch.setattr(protein.requests, "get", lambda *_args, **_kwargs: response)

    with pytest.raises(HTTPException) as error:
        protein.download_pdb("1ABC", user=SimpleNamespace(id=1234))

    assert error.value.status_code == 502
    assert error.value.detail == "RCSB PDB structure download failed"
    assert "private transport detail" not in error.value.detail
    assert response.closed
    assert list(tmp_path.iterdir()) == []


def test_rcsb_network_failure_returns_generic_bad_gateway(monkeypatch) -> None:
    def fail(*_args, **_kwargs):
        raise requests.Timeout("sensitive transport details")

    monkeypatch.setattr(protein.requests, "post", fail)
    with pytest.raises(HTTPException) as error:
        protein.search_protein("kinase")
    assert error.value.status_code == 502
    assert error.value.detail == "RCSB PDB search request failed"


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"result_set": {}},
        {"result_set": [{"identifier": "not-a-pdb-id", "score": 1.0}]},
        {"result_set": [{"identifier": "1ABC", "score": float("nan")}]},
        {"result_set": [{"identifier": "1ABC", "score": True}]},
        {"result_set": [{"identifier": "1ABC", "score": 1.0}] * 11},
    ],
)
def test_rcsb_search_rejects_malformed_or_unbounded_results(monkeypatch, payload) -> None:
    monkeypatch.setattr(
        protein.requests,
        "post",
        lambda *_args, **_kwargs: FakeResponse(payload=payload),
    )

    with pytest.raises(HTTPException) as error:
        protein.search_protein("kinase")

    assert error.value.status_code == 502
    assert error.value.detail == "RCSB PDB returned an invalid search response"


def test_rcsb_search_accepts_valid_empty_results(monkeypatch) -> None:
    expected = {"result_type": "entry", "total_count": 0, "result_set": []}
    monkeypatch.setattr(
        protein.requests,
        "post",
        lambda *_args, **_kwargs: FakeResponse(payload=expected),
    )

    assert protein.search_protein("kinase") == expected


def test_protein_files_are_scoped_to_the_requesting_user(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(protein, "get_settings", lambda: SimpleNamespace(storage_dir=tmp_path))
    monkeypatch.setattr(file_service, "get_settings", lambda: SimpleNamespace(storage_dir=tmp_path))
    user_file = tmp_path / "users" / "10" / "proteins" / "1ABC.pdb"
    user_file.parent.mkdir(parents=True)
    user_file.write_text("private per-user test protein", encoding="utf-8")

    response = protein.get_protein_file("1ABC", "pdb", user=SimpleNamespace(id=10))
    assert Path(response.path) == user_file
    with pytest.raises(HTTPException) as other_user:
        protein.get_protein_file("1ABC", "pdb", user=SimpleNamespace(id=11))
    assert other_user.value.status_code == 404


def test_rcsb_download_prepare_and_owner_file_retrieval_workflow(monkeypatch, tmp_path: Path) -> None:
    if shutil.which("obabel") is None:
        pytest.skip("Open Babel executable is unavailable")
    monkeypatch.setattr(protein, "get_settings", lambda: SimpleNamespace(storage_dir=tmp_path))
    monkeypatch.setattr(file_service, "get_settings", lambda: SimpleNamespace(storage_dir=tmp_path))
    structure = """HEADER    GLYCINE BACKBONE INTEGRATION FIXTURE
ATOM      1  N   GLY A   1       0.000   0.000   0.000  1.00 20.00           N
ATOM      2  CA  GLY A   1       1.450   0.000   0.000  1.00 20.00           C
ATOM      3  C   GLY A   1       2.000   1.400   0.000  1.00 20.00           C
ATOM      4  O   GLY A   1       1.200   2.300   0.000  1.00 20.00           O
TER
END
"""
    monkeypatch.setattr(
        protein.requests,
        "get",
        lambda *_args, **_kwargs: FakeResponse(text=structure),
    )
    user = SimpleNamespace(id=2718)

    download_result = protein.download_pdb("1abc", user=user)
    prepare_result = protein.prepare_protein("1ABC", user=user)
    file_response = protein.get_protein_file("1ABC", "pdbqt", user=user)
    output = Path(file_response.path)
    converter.validate_receptor_pdbqt(output)

    assert download_result["file_url"] == "/protein/files/1ABC/pdb"
    assert prepare_result["file_url"] == "/protein/files/1ABC/pdbqt"
    assert output.parent == tmp_path / "users" / "2718" / "proteins"
    assert len([line for line in output.read_text(encoding="utf-8").splitlines() if line.startswith(("ATOM", "HETATM"))]) >= 4
