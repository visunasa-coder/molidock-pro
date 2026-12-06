from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import ScientificDataArtifact, User
from app.services import data_lifecycle as lifecycle


def _database():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return engine


def test_temporary_artifact_is_owner_scoped_and_cleanup_keeps_archive(tmp_path: Path, monkeypatch) -> None:
    engine = _database()
    settings = SimpleNamespace(storage_dir=tmp_path)
    monkeypatch.setattr(lifecycle, "_retrieve", lambda *_args: ("RCSB PDB", "1ABC", "https://www.rcsb.org/structure/1ABC", b"ATOM\n"))
    with Session(engine) as db:
        owner = User(email="temporary-owner@example.test", password_hash="x")
        other = User(email="temporary-other@example.test", password_hash="x")
        db.add_all([owner, other])
        db.commit()
        temporary = lifecycle.retrieve_selected_record(db, owner.id, "rcsb_pdb", "1ABC", settings)
        archive_policy = lifecycle.set_policy(db, other.id, "archive")
        assert archive_policy["retention_mode"] == "archive"
        archived = lifecycle.retrieve_selected_record(db, other.id, "rcsb_pdb", "1ABC", settings)
        row = db.get(ScientificDataArtifact, temporary["id"])
        row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()

        cleaned = lifecycle.cleanup_expired(db, user_id=owner.id, settings=settings)
        assert cleaned["removed_artifacts"] == 1
        assert db.get(ScientificDataArtifact, temporary["id"]).deleted_at is not None
        archive_row = db.get(ScientificDataArtifact, archived["id"])
        assert archive_row.deleted_at is None
        assert lifecycle.artifact_path(db, other.id, archived["id"], settings)[0].is_file()
        assert lifecycle.list_artifacts(db, owner.id) == []
    engine.dispose()


def test_persistent_cache_policy_is_rejected(tmp_path: Path, monkeypatch) -> None:
    import pytest

    engine = _database()
    with Session(engine) as db:
        user = User(email="cache-owner@example.test", password_hash="x")
        db.add(user)
        db.commit()
        with pytest.raises(ValueError, match="persistent caching is disabled"):
            lifecycle.set_policy(db, user.id, "cached", cache_days=2)
    engine.dispose()


def test_uniprot_selected_fasta_is_validated_and_uses_existing_retention_lifecycle(tmp_path: Path, monkeypatch) -> None:
    class Response:
        status_code = 200
        headers = {"Content-Length": "28"}
        encoding = "utf-8"

        def __init__(self):
            self.closed = False

        def raise_for_status(self):
            return None

        def iter_content(self, chunk_size):
            assert chunk_size == 64 * 1024
            yield b">sp|P12345|TEST_HUMAN\nMKWVTF\n"

        def close(self):
            self.closed = True

    response = Response()
    observed = {}
    monkeypatch.setattr(lifecycle.requests, "get", lambda url, **kwargs: observed.update(url=url, kwargs=kwargs) or response)
    record = lifecycle._retrieve("uniprot", "p12345")
    assert record[0] == "UniProtKB"
    assert record[1] == "P12345"
    assert record[3].startswith(b">sp|P12345|")
    assert observed["url"] == "https://rest.uniprot.org/uniprotkb/P12345.fasta"
    assert observed["kwargs"]["timeout"] == (3, 10)
    assert response.closed is True


def test_legacy_cached_policy_retrieves_online_as_temporary(tmp_path: Path, monkeypatch) -> None:
    engine = _database()
    calls = []
    monkeypatch.setattr(lifecycle, "_retrieve", lambda *_args: (
        calls.append(1) or "UniProtKB", "P12345", "https://www.uniprot.org/uniprotkb/P12345", b">sp|P12345|TEST\nMKWVTF\n",
    ))
    settings = SimpleNamespace(storage_dir=tmp_path)
    with Session(engine) as db:
        user = User(email="uniprot-cache@example.test", password_hash="x")
        db.add(user)
        db.commit()
        # Simulate a legacy database policy without changing the schema.
        from app.models import ScientificDataPolicy
        db.add(ScientificDataPolicy(user_id=user.id, retention_mode="cached", cache_retention_days=3))
        db.commit()
        first = lifecycle.retrieve_selected_record(db, user.id, "uniprot", "P12345", settings)
        second = lifecycle.retrieve_selected_record(db, user.id, "uniprot", "p12345", settings)
        assert first["id"] != second["id"]
        assert first["retention_mode"] == second["retention_mode"] == "temporary"
        assert first["provider"] == "UniProtKB"
        assert first["file_name"].endswith(".fasta")
        assert calls == [1, 1]
    engine.dispose()


def test_ncbi_gene_retrieval_downloads_only_selected_bounded_summary(monkeypatch):
    import json
    from app.config import Settings
    import pytest

    class Response:
        headers = {"Content-Length": "75"}
        encoding = "utf-8"

        def __init__(self):
            self.closed = False

        def raise_for_status(self):
            return None

        def iter_content(self, chunk_size):
            assert chunk_size == 64 * 1024
            yield json.dumps({"result": {"5": {"uid": "5", "name": "TEST1", "description": "Example gene"}}}).encode()

        def close(self):
            self.closed = True

    settings = Settings(ncbi_tool="molidock-pro-test", ncbi_email="research@example.test")
    monkeypatch.setattr("app.config.get_settings", lambda: settings)
    response = Response()
    observed = {}
    monkeypatch.setattr(lifecycle.requests, "get", lambda url, **kwargs: observed.update(url=url, kwargs=kwargs) or response)
    provider, identifier, source, content = lifecycle._retrieve("ncbi_gene", "5")
    assert (provider, identifier, source) == ("NCBI Gene", "5", "https://www.ncbi.nlm.nih.gov/gene/5")
    assert json.loads(content)["summary"]["name"] == "TEST1"
    assert observed["kwargs"]["params"]["db"] == "gene"
    assert observed["kwargs"]["params"]["id"] == "5"
    assert observed["kwargs"]["timeout"] == (3, 10)
    assert response.closed
    with pytest.raises(ValueError):
        lifecycle._retrieve("ncbi_gene", "5,6")


def test_clinvar_retrieval_is_one_selected_variation_summary(monkeypatch):
    import json
    from app.config import Settings

    class Response:
        headers = {}
        encoding = "utf-8"

        def raise_for_status(self):
            return None

        def iter_content(self, chunk_size):
            yield json.dumps({"result": {"420": {"uid": "420", "title": "VCV test record"}}}).encode()

        def close(self):
            self.closed = True

    response = Response()
    response.closed = False
    settings = Settings(ncbi_tool="molidock-pro-test")
    monkeypatch.setattr("app.config.get_settings", lambda: settings)
    observed = {}
    monkeypatch.setattr(lifecycle.requests, "get", lambda url, **kwargs: observed.update(url=url, kwargs=kwargs) or response)
    provider, identifier, source, content = lifecycle._retrieve("clinvar", "420")
    assert provider == "NCBI ClinVar"
    assert identifier == "420"
    assert source.endswith("/clinvar/variation/420/")
    assert json.loads(content)["summary"]["title"] == "VCV test record"
    assert observed["kwargs"]["params"]["db"] == "clinvar"
    assert response.closed


def test_selected_record_holds_persistent_storage_reservation_until_commit(tmp_path: Path, monkeypatch) -> None:
    from sqlalchemy.orm import sessionmaker
    from app.services import storage_accounting, storage_reservations

    database_path = tmp_path / "gateway-reservations.sqlite"
    engine = create_engine(f"sqlite:///{database_path.as_posix()}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    database_url = str(engine.url)
    settings = SimpleNamespace(storage_dir=tmp_path / "store", database_url=database_url)
    monkeypatch.setattr("app.database.SessionLocal", factory)
    monkeypatch.setattr(storage_reservations, "SessionLocal", factory)
    monkeypatch.setattr(storage_reservations, "get_settings", lambda: settings)
    monkeypatch.setattr("app.config.get_settings", lambda: settings)
    content = b"ATOM  bounded record\n"
    monkeypatch.setattr(lifecycle, "_retrieve", lambda *_args: ("RCSB PDB", "1ABC", "https://www.rcsb.org/structure/1ABC", content))
    observed = []
    original_replace = lifecycle.os.replace

    def check_reservation_before_publish(source, destination):
        observed.append(storage_accounting._active_storage_reservations(database_url))
        return original_replace(source, destination)

    monkeypatch.setattr(lifecycle.os, "replace", check_reservation_before_publish)
    with factory() as db:
        user = User(email="persistent-reservation@example.test", password_hash="x")
        db.add(user)
        db.commit()
        artifact = lifecycle.retrieve_selected_record(db, user.id, "rcsb_pdb", "1ABC", settings)
        assert artifact["size_bytes"] == len(content)
        assert observed == [len(content)]
        assert storage_accounting._active_storage_reservations(database_url) == 0
    engine.dispose()
