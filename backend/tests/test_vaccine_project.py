import hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models import User, VaccineProject
from app.routers import vaccine
from app.services.vaccine_design import profile_sequence
from app.services.vaccine_reports import build_markdown_report, write_vaccine_artifacts
from app.schemas import (
    VaccineAnalysisRequest,
    VaccineConstructRequest,
    VaccineProjectCreate,
)


SEQUENCE = "SLYNTVATLYCVHQRIDVACDEFGHIKLMNPQRSTVWY"


@pytest.mark.parametrize(
    ("endpoint", "arguments", "provider_name"),
    [
        (
            vaccine.predict_mhc,
            {"fasta": SEQUENCE, "mhc_class": "mhc-i", "alleles": "HLA-A*02:01", "peptide_length": 9, "method": "recommended", "rank_threshold": None},
            "predict_mhc_binding",
        ),
        (
            vaccine.predict_bcell,
            {"fasta": SEQUENCE, "method": "Bepipred-2.0"},
            "predict_bcell_epitopes",
        ),
        (
            vaccine.predict_processing,
            {"fasta": SEQUENCE, "alleles": "HLA-A*02:01", "peptide_length": 9},
            "predict_mhci_processing",
        ),
    ],
)
def test_standalone_vaccine_predictors_require_consent_before_provider_call(
    monkeypatch, endpoint, arguments, provider_name
) -> None:
    def unexpected_provider_call(**_kwargs):
        pytest.fail("provider must not be called without explicit sequence consent")

    monkeypatch.setattr(vaccine, provider_name, unexpected_provider_call)
    with pytest.raises(HTTPException) as error:
        endpoint(
            **arguments,
            consent_external_sequence_processing=False,
            user=SimpleNamespace(id=7),
        )
    assert error.value.status_code == 403


def test_project_analysis_requires_consent_without_changing_project(monkeypatch) -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        user = User(email="consent-required@example.org", password_hash="hashed")
        db.add(user)
        db.commit()
        db.refresh(user)
        monkeypatch.setattr(vaccine, "persist_vaccine_artifacts", persist_without_files)
        created = vaccine.create_vaccine_project(
            VaccineProjectCreate(name="Consent test", fasta=SEQUENCE), db=db, user=user
        )
        monkeypatch.setattr(
            vaccine,
            "predict_mhc_binding",
            lambda **_kwargs: pytest.fail("provider must not be called without consent"),
        )
        with pytest.raises(HTTPException) as error:
            vaccine.analyze_vaccine_project(
                created["id"], VaccineAnalysisRequest(), db=db, user=user
            )
        assert error.value.status_code == 403
        db.expire_all()
        project = db.get(VaccineProject, created["id"])
        assert project.status == "profiled"
        assert project.config_json == {}


def test_blast_submission_requires_consent_before_provider_call(monkeypatch) -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        user = User(email="blast-consent-required@example.org", password_hash="hashed")
        db.add(user)
        db.commit()
        db.refresh(user)
        monkeypatch.setattr(vaccine, "persist_vaccine_artifacts", persist_without_files)
        created = vaccine.create_vaccine_project(
            VaccineProjectCreate(name="BLAST consent test", fasta=SEQUENCE), db=db, user=user
        )
        monkeypatch.setattr(
            vaccine,
            "submit_blastp",
            lambda *_args, **_kwargs: pytest.fail("BLAST must not be submitted without consent"),
        )
        with pytest.raises(HTTPException) as error:
            vaccine.submit_project_blast(
                created["id"],
                database="swissprot",
                consent_external_sequence_processing=False,
                db=db,
                user=user,
            )
        assert error.value.status_code == 403


def test_consented_blast_submission_records_provider_consent(monkeypatch) -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        user = User(email="blast-consent-granted@example.org", password_hash="hashed")
        db.add(user)
        db.commit()
        db.refresh(user)
        monkeypatch.setattr(vaccine, "persist_vaccine_artifacts", persist_without_files)
        created = vaccine.create_vaccine_project(
            VaccineProjectCreate(name="BLAST consent granted", fasta=SEQUENCE), db=db, user=user
        )
        monkeypatch.setattr(
            vaccine,
            "submit_blastp",
            lambda *_args, **_kwargs: {
                "rid": "PUBLIC-TEST-RID",
                "database": "swissprot",
                "provider": "NCBI BLAST",
                "providerUrl": "https://blast.ncbi.nlm.nih.gov/",
            },
        )
        result = vaccine.submit_project_blast(
            created["id"],
            database="swissprot",
            consent_external_sequence_processing=True,
            db=db,
            user=user,
        )
        assert result["status"] == "submitted"
        assert result["externalSequenceSubmissionConsent"]["confirmed"] is True
        assert result["externalSequenceSubmissionConsent"]["provider"] == "NCBI BLAST"


def persist_without_files(project, db: Session) -> None:
    db.add(project)
    db.commit()
    db.refresh(project)


def test_vaccine_report_exports_keep_analysis_provenance(tmp_path) -> None:
    sequence_hash = hashlib.sha256(SEQUENCE.encode("ascii")).hexdigest()
    project = VaccineProject(
        id="project-provenance-test",
        user_id=1,
        name="Provenance test",
        source_accession="P12345",
        sequence=SEQUENCE,
        status="analyzed",
        config_json={},
        result_json={
            "sequenceProfile": profile_sequence(SEQUENCE),
            "analysisProvenance": {
                "analyzedAtUtc": "2026-11-22T12:00:00+00:00",
                "inputSequenceSha256": sequence_hash,
                "predictors": {
                    "mhcI": {
                        "provider": "IEDB Analysis Resource",
                        "method": "recommended_epitope",
                        "alleles": ["HLA-A*02:01"],
                        "peptideLength": 9,
                        "rankThresholdPercent": 1.0,
                    }
                },
                "candidateRanking": {
                    "name": "MoliDock Pro deterministic heuristic",
                    "formula": "Reference test formula",
                    "limitations": "Prioritization only.",
                },
            },
        },
    )

    files = write_vaccine_artifacts(project, tmp_path / "vaccine", storage_settings=SimpleNamespace(storage_dir=tmp_path, database_url=""))

    report = Path(files["report"]).read_text(encoding="utf-8")
    result_json = Path(files["resultJson"]).read_text(encoding="utf-8")
    assert sequence_hash in report
    assert "Reference test formula" in report
    assert sequence_hash in result_json
    assert Path(files["antigenFasta"]).is_file()


def test_vaccine_exports_neutralize_markdown_and_fasta_header_injection(tmp_path) -> None:
    project = VaccineProject(
        id="project-export-safety",
        user_id=1,
        name="Trial\n## Injected <script>alert(1)</script>",
        source_accession="NP_123\n>fake-record\nACDEFGHIK",
        sequence=SEQUENCE,
        status="profiled",
        config_json={},
        result_json={},
    )

    files = write_vaccine_artifacts(project, tmp_path / "safe-export", storage_settings=SimpleNamespace(storage_dir=tmp_path, database_url=""))
    report = Path(files["report"]).read_text(encoding="utf-8")
    fasta = Path(files["antigenFasta"]).read_text(encoding="utf-8")

    assert "## Injected" not in report
    assert "<script>" not in report
    assert not any(line.startswith("## Injected") for line in report.splitlines())
    assert len([line for line in fasta.splitlines() if line.startswith(">")]) == 1
    assert fasta.splitlines()[0].startswith(">NP_123_fake-record_ACDEFGHIK")


def test_project_analysis_and_construct_flow(monkeypatch) -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)

    with Session(engine) as db:
        user = User(
            email="scientist@example.com",
            full_name="Scientist",
            password_hash="hashed",
        )
        db.add(user)
        db.commit()
        db.refresh(user)

        monkeypatch.setattr(vaccine, "persist_vaccine_artifacts", persist_without_files)
        created = vaccine.create_vaccine_project(
            VaccineProjectCreate(name="Test vaccine", fasta=SEQUENCE),
            db=db,
            user=user,
        )
        assert created["status"] == "profiled"
        assert created["results"]["sequenceProfile"]["length"] == len(SEQUENCE)

        def fake_mhc(**kwargs):
            peptide = kwargs["sequence"][: kwargs["peptide_length"]]
            return {
                "results": [
                    {
                        "allele": kwargs["alleles"][0],
                        "start": 1,
                        "end": len(peptide),
                        "length": len(peptide),
                        "peptide": peptide,
                        "core": peptide,
                        "rankPercent": 0.5,
                        "isBinder": True,
                    }
                ],
                "totalPredictions": 1,
            }

        monkeypatch.setattr(vaccine, "predict_mhc_binding", fake_mhc)
        monkeypatch.setattr(
            vaccine,
            "predict_bcell_epitopes",
            lambda **kwargs: {
                "regions": [
                    {
                        "start": 1,
                        "end": 8,
                        "length": 8,
                        "sequence": kwargs["sequence"][:8],
                        "meanScore": 0.7,
                        "maxScore": 0.8,
                    }
                ],
                "regionCount": 1,
            },
        )
        monkeypatch.setattr(
            vaccine,
            "predict_mhci_processing",
            lambda **kwargs: {
                "results": [
                    {
                        "allele": kwargs["alleles"][0],
                        "start": 1,
                        "peptide": kwargs["sequence"][: kwargs["peptide_length"]],
                        "totalScore": 1.0,
                    }
                ]
            },
        )

        analyzed = vaccine.analyze_vaccine_project(
            created["id"],
            VaccineAnalysisRequest(consent_external_sequence_processing=True),
            db=db,
            user=user,
        )
        assert analyzed["status"] == "analyzed"
        assert analyzed["results"]["candidates"]
        provenance = analyzed["results"]["analysisProvenance"]
        assert provenance["inputSequenceSha256"] == hashlib.sha256(SEQUENCE.encode("ascii")).hexdigest()
        assert provenance["externalSequenceSubmissionConsent"]["confirmed"] is True
        assert provenance["predictors"]["mhcI"]["alleles"] == [
            "HLA-A*01:01", "HLA-A*02:01", "HLA-A*03:01", "HLA-A*24:02",
        ]
        assert provenance["predictors"]["mhcI"]["method"] == "recommended_epitope"
        assert "not calibrated probabilities" in provenance["candidateRanking"]["limitations"]
        report = build_markdown_report(db.get(vaccine.VaccineProject, created["id"]))
        assert "Input sequence SHA-256" in report
        assert provenance["inputSequenceSha256"] in report
        assert "IEDB Analysis Resource / recommended_epitope" in report
        assert "Ranking formula:" in report
        candidate_id = analyzed["results"]["candidates"][0]["id"]

        constructed = vaccine.build_vaccine_construct(
            created["id"],
            VaccineConstructRequest(candidate_ids=[candidate_id]),
            db=db,
            user=user,
        )
        assert constructed["status"] == "construct_ready"
        assert constructed["results"]["construct"]["epitopeCount"] == 1


def test_unexpected_prediction_failure_persists_terminal_project_status(monkeypatch) -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)

    with Session(engine) as db:
        user = User(email="prediction-failure@example.com", password_hash="hashed")
        db.add(user)
        db.commit()
        db.refresh(user)
        monkeypatch.setattr(vaccine, "persist_vaccine_artifacts", persist_without_files)
        created = vaccine.create_vaccine_project(
            VaccineProjectCreate(name="Failure test", fasta=SEQUENCE), db=db, user=user
        )

        def fail_prediction(**_kwargs):
            raise RuntimeError("private provider detail")

        monkeypatch.setattr(
            vaccine,
            "predict_mhc_binding",
            fail_prediction,
        )

        with pytest.raises(HTTPException) as error:
            vaccine.analyze_vaccine_project(
                created["id"], VaccineAnalysisRequest(consent_external_sequence_processing=True), db=db, user=user
            )

        assert error.value.status_code == 502
        assert "private provider detail" not in error.value.detail
        db.expire_all()
        persisted = db.get(VaccineProject, created["id"])
        assert persisted.status == "prediction_failed"


def test_invalid_predictor_shape_persists_terminal_project_status(monkeypatch) -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)

    with Session(engine) as db:
        user = User(email="invalid-prediction@example.com", password_hash="hashed")
        db.add(user)
        db.commit()
        db.refresh(user)
        monkeypatch.setattr(vaccine, "persist_vaccine_artifacts", persist_without_files)
        created = vaccine.create_vaccine_project(
            VaccineProjectCreate(name="Invalid result test", fasta=SEQUENCE), db=db, user=user
        )
        monkeypatch.setattr(
            vaccine,
            "predict_mhc_binding",
            lambda **_kwargs: {"results": [], "totalPredictions": 0},
        )
        monkeypatch.setattr(
            vaccine,
            "predict_bcell_epitopes",
            lambda **_kwargs: {"regions": [{"start": 1}], "regionCount": 1},
        )
        monkeypatch.setattr(
            vaccine,
            "predict_mhci_processing",
            lambda **_kwargs: {"results": []},
        )

        with pytest.raises(HTTPException) as error:
            vaccine.analyze_vaccine_project(
                created["id"], VaccineAnalysisRequest(consent_external_sequence_processing=True), db=db, user=user
            )

        assert error.value.status_code == 502
        assert error.value.detail == "Vaccine analysis returned invalid predictor data."
        db.expire_all()
        persisted = db.get(VaccineProject, created["id"])
        assert persisted.status == "prediction_failed"
