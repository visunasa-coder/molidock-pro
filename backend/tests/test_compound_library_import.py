import hashlib

from sqlalchemy import select
import pytest
from fastapi import HTTPException

from app.models import CompoundRecord
from app.security import create_access_token
from app.services.compound_import import parse_compound_library_csv
from test_api_security import api_client, make_user


BOUNDARY = "molidock-csv-import-test"


def _multipart_csv(filename: str, content: bytes) -> tuple[bytes, dict[str, str]]:
    body = (
        f"--{BOUNDARY}\r\n"
        f'Content-Disposition: form-data; name="library_file"; filename="{filename}"\r\n'
        "Content-Type: text/csv\r\n\r\n"
    ).encode("ascii") + content + f"\r\n--{BOUNDARY}--\r\n".encode("ascii")
    return body, {"content-type": f"multipart/form-data; boundary={BOUNDARY}"}


def test_csv_parser_preserves_row_scoped_invalid_reasons_and_structure_candidates():
    candidates, failures = parse_compound_library_csv(
        b"Name, SMILES ,source\r\nEthanol,CCO,local\r\nBad structure,not-smiles ???,local\r\n,CC,local\r\n"
    )
    assert [item["canonical_smiles"] for item in candidates] == ["CCO"]
    assert candidates[0]["source"] == "local"
    assert [item["row"] for item in failures] == [3, 4]
    assert "Invalid SMILES" in failures[0]["reason"]


def test_csv_parser_rejects_row_overflow_and_bounded_input_excess():
    candidates, failures = parse_compound_library_csv(
        b"name,smiles\nEthanol,CCO,ignored\nWater,O\n"
    )
    assert [item["name"] for item in candidates] == ["Water"]
    assert failures[0]["row"] == 2
    assert "more values" in failures[0]["reason"]

    with pytest.raises(HTTPException) as error:
        parse_compound_library_csv(b"x" * (2 * 1024 * 1024 + 1))
    assert error.value.status_code == 413


def test_authenticated_library_import_is_owner_scoped_and_reports_duplicates(api_client):
    client, sessions = api_client
    with sessions() as db:
        owner = make_user(db, "csv-import-owner@example.org")
        other = make_user(db, "csv-import-other@example.org")
        db.add(CompoundRecord(
            user_id=other.id,
            name="Foreign aspirin",
            input_smiles="CC(=O)Oc1ccccc1C(=O)O",
            canonical_smiles="CC(=O)Oc1ccccc1C(=O)O",
            descriptor_json={},
        ))
        db.commit()
        owner_id = owner.id
        other_id = other.id

    csv_bytes = (
        b"name,smiles,source,source_identifier\n"
        b"Ethanol,CCO,fixture,ethanol-1\n"
        b"Aspirin,CC(=O)Oc1ccccc1C(=O)O,fixture,aspirin-1\n"
        b"Aspirin duplicate,O=C(O)c1ccccc1OC(C)=O,fixture,aspirin-2\n"
        b"Invalid molecule,not-smiles ???,fixture,bad-1\n"
    )
    body, headers = _multipart_csv("library.csv", csv_bytes)
    owner_headers = {"Authorization": f"Bearer {create_access_token(str(owner_id))}", **headers}
    response = client.post("/chemistry/library/import", raw_body=body, headers=owner_headers)
    assert response.status_code == 200, response._body
    payload = response.json()
    assert payload["status"] == "partial"
    assert payload["input_sha256"] == hashlib.sha256(csv_bytes).hexdigest()
    assert payload["imported_count"] == 2
    assert payload["duplicate_count"] == 1
    assert payload["failed_count"] == 1
    assert payload["duplicates"][0]["row"] == 4
    assert "duplicates an earlier row" in payload["duplicates"][0]["reason"]
    assert payload["failures"][0]["row"] == 5
    assert "no target-binding" in payload["method"]["limitations"]

    with sessions() as db:
        owner_rows = db.scalars(select(CompoundRecord).where(CompoundRecord.user_id == owner_id)).all()
        other_rows = db.scalars(select(CompoundRecord).where(CompoundRecord.user_id == other_id)).all()
    assert {row.name for row in owner_rows} == {"Ethanol", "Aspirin"}
    assert [row.name for row in other_rows] == ["Foreign aspirin"]


def test_csv_import_rejects_wrong_extension_bad_headers_and_excess_size(api_client):
    client, sessions = api_client
    with sessions() as db:
        owner = make_user(db, "csv-import-validation@example.org")
        owner_id = owner.id
    token_header = {"Authorization": f"Bearer {create_access_token(str(owner_id))}"}
    body, headers = _multipart_csv("library.txt", b"name,smiles\nEthanol,CCO\n")
    auth = {**token_header, **headers}
    wrong_extension = client.post("/chemistry/library/import", raw_body=body, headers=auth)
    assert wrong_extension.status_code == 400

    body, headers = _multipart_csv("library.csv", b"compound,structure\nEthanol,CCO\n")
    auth = {**token_header, **headers}
    bad_headers = client.post("/chemistry/library/import", raw_body=body, headers=auth)
    assert bad_headers.status_code == 400

    body, headers = _multipart_csv("library.csv", b"name,smiles\n" + b"x" * (2 * 1024 * 1024 + 1))
    auth = {**token_header, **headers}
    excess_size = client.post("/chemistry/library/import", raw_body=body, headers=auth)
    assert excess_size.status_code == 413
