"""License-aware, source-preserving phytochemical catalog."""

from datetime import datetime, timezone
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import require_platform_admin
from app.models import PhytochemicalActivity, PhytochemicalOccurrence, PhytochemicalRecord, User
from app.config import get_settings
from app.deps import get_current_user
from app.services.coconut_catalog import CatalogUnavailable, catalog_status, search_catalog as search_read_only_coconut


router = APIRouter(prefix="/phytochemicals", tags=["phytochemical intelligence"])


@router.get("/coconut-local/status")
def local_coconut_status(user: User = Depends(get_current_user)) -> dict:
    """Describe the optional operator-configured source without exposing its path."""
    try:
        return catalog_status(getattr(get_settings(), "server_coconut_catalog_path", None))
    except CatalogUnavailable as exc:
        return {"available": False, "configured": True, "reason": str(exc)}


@router.get("/coconut-local/records")
def search_local_coconut(
    user: User = Depends(get_current_user),
    q: str = Query(default="", max_length=300),
    formula: str = Query(default="", max_length=120),
    molecular_weight_min: float | None = Query(default=None, ge=0, le=100000),
    molecular_weight_max: float | None = Query(default=None, ge=0, le=100000),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=1000000),
) -> dict:
    if molecular_weight_min is not None and molecular_weight_max is not None and molecular_weight_min > molecular_weight_max:
        raise HTTPException(status_code=422, detail="Minimum molecular weight must not exceed maximum.")
    path = getattr(get_settings(), "server_coconut_catalog_path", None)
    if path is None:
        raise HTTPException(status_code=503, detail="No read-only COCONUT source is configured by the platform operator.")
    try:
        return search_read_only_coconut(
            path, q=q, formula=formula, molecular_weight_min=molecular_weight_min,
            molecular_weight_max=molecular_weight_max, limit=limit, offset=offset,
        )
    except CatalogUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

# Policies are conservative defaults, not legal opinions. Dataset-specific terms
# must be recorded and reviewed before records can be redistributed.
PROVIDER_POLICIES = {
    "PubChem": {"access": "PUG REST/API", "commercial_use": "check each contributing source", "redistribution": "check each contributing source", "bulk_download": "exceptions apply by data source", "policy_source": "https://pubchem.ncbi.nlm.nih.gov/docs/downloads", "enabled": False},
    "COCONUT": {"access": "official release download (CSV/SDF); API requires authentication", "commercial_use": "allowed for the curated CC0 release", "redistribution": "allowed under CC0-1.0; preserve dataset identity and provenance", "bulk_download": "official release downloads; check size and version before sync", "policy_source": "https://coconut.naturalproducts.net/download", "verified_release": "2026-11", "approved_license_ids": ["CC0-1.0"], "enabled": True},
    "LOTUS": {"access": "official dataset/API", "commercial_use": "verify exact release terms", "redistribution": "release-level license needs verification", "bulk_download": "verify exact release terms", "policy_source": "https://rdfportal.github.io/website/dataset/lotus/", "enabled": False},
    "ChEMBL": {"access": "official API", "commercial_use": "review current terms", "redistribution": "review record/source terms", "bulk_download": "only under dataset terms", "enabled": False},
    "IMPPAT": {"access": "official portal", "commercial_use": "approval/terms review required", "redistribution": "disabled pending review", "bulk_download": "disabled pending approval", "enabled": False},
    "NPASS": {"access": "official portal", "commercial_use": "approval/terms review required", "redistribution": "disabled pending review", "bulk_download": "disabled pending approval", "enabled": False},
    "KNApSAcK": {"access": "official portal", "commercial_use": "review current terms", "redistribution": "review current terms", "bulk_download": "disabled pending review", "enabled": False},
    "FooDB": {"access": "official portal/API", "commercial_use": "review current terms", "redistribution": "review current terms", "bulk_download": "disabled pending review", "enabled": False},
    "PhytoHub": {"access": "official portal", "commercial_use": "approval/terms review required", "redistribution": "disabled pending review", "bulk_download": "disabled pending approval", "enabled": False},
    "Natural Products Atlas": {"access": "official API/dataset", "commercial_use": "verify release license and record scope", "redistribution": "attribution/version required", "bulk_download": "only under release terms", "enabled": False},
    "USDA_DUKE": {"access": "USDA Ag Data Commons public dataset", "commercial_use": "CC0-1.0", "redistribution": "CC0-1.0 with source attribution and provenance", "bulk_download": "official USDA-hosted release; bounded archive import", "policy_source": "https://catalog.data.gov/dataset/dr-dukes-phytochemical-and-ethnobotanical-databases", "verified_release": "2025-11-21", "approved_license_ids": ["CC0-1.0"], "enabled": True},
    "Dr. Duke": {"access": "legacy alias; use USDA_DUKE for official release", "commercial_use": "not independently verified", "redistribution": "not independently verified", "bulk_download": "disabled", "enabled": False},
}


class OccurrenceInput(BaseModel):
    botanical_name: str = Field(min_length=1, max_length=300)
    taxon_id: str = Field(default="", max_length=120)
    plant_part: str = Field(default="", max_length=200)
    geographic_context: str = Field(default="", max_length=300)
    evidence_reference: str = Field(default="", max_length=500)
    provider_occurrence_id: str = Field(min_length=1, max_length=200)
    provenance: dict = Field(default_factory=dict)


class CatalogIngest(BaseModel):
    name: str = Field(min_length=1, max_length=300)
    canonical_smiles: str = Field(default="", max_length=10000)
    inchikey: str = Field(default="", max_length=32)
    molecular_formula: str = Field(default="", max_length=120)
    molecular_weight: float | None = Field(default=None, gt=0, le=100000)
    provider: str = Field(min_length=1, max_length=100)
    provider_record_id: str = Field(min_length=1, max_length=200)
    provider_version: str = Field(default="", max_length=120)
    license_id: str = Field(min_length=1, max_length=200)
    commercial_use: bool = False
    redistribution_allowed: bool = False
    attribution: str = Field(default="", max_length=4000)
    provenance: dict = Field(default_factory=dict)
    occurrences: list[OccurrenceInput] = Field(default_factory=list, max_length=1000)


@router.get("/providers")
def provider_policies() -> dict:
    return {"providers": PROVIDER_POLICIES, "policy_note": "Confirm the exact dataset release and record-level terms before ingestion; public access alone does not grant redistribution rights."}


@router.post("/records", status_code=status.HTTP_201_CREATED)
def ingest_catalog_record(
    payload: CatalogIngest,
    db: Session = Depends(get_db),
    _admin: User = Depends(require_platform_admin),
) -> dict:
    provider = payload.provider.strip()
    if provider not in PROVIDER_POLICIES:
        raise HTTPException(status_code=422, detail="Provider is not present in the reviewed provider policy registry.")
    policy = PROVIDER_POLICIES[provider]
    approved_licenses = policy.get("approved_license_ids", [])
    if payload.commercial_use and payload.license_id not in approved_licenses:
        raise HTTPException(status_code=403, detail="Commercial reuse is not enabled for this source license; record-level terms require review.")
    if payload.redistribution_allowed and payload.license_id not in approved_licenses:
        raise HTTPException(status_code=403, detail="Redistribution is not enabled for this source license; record-level terms require review.")
    if provider == "COCONUT" and payload.provider_version != policy["verified_release"]:
        raise HTTPException(status_code=409, detail="COCONUT reuse policy is verified only for the recorded 2026-11 curated release; review the exact release before import.")
    if provider == "USDA_DUKE" and payload.provider_version != policy["verified_release"]:
        raise HTTPException(status_code=409, detail="USDA Dr. Duke reuse policy is verified only for the recorded 2025-11-21 release.")
    if payload.redistribution_allowed and not payload.attribution.strip():
        raise HTTPException(status_code=422, detail="Redistributable records require explicit attribution.")
    record = db.execute(select(PhytochemicalRecord).where(
        PhytochemicalRecord.provider == provider,
        PhytochemicalRecord.provider_record_id == payload.provider_record_id,
    )).scalar_one_or_none()
    now = datetime.now(timezone.utc)
    values = payload.model_dump(exclude={"occurrences", "molecular_weight", "provenance"})
    values.update(provider=provider, molecular_weight=Decimal(str(payload.molecular_weight)) if payload.molecular_weight is not None else None,
                  provenance_json=payload.provenance, updated_at=now)
    if record is None:
        record = PhytochemicalRecord(**values)
        db.add(record)
        db.flush()
    else:
        for key, value in values.items():
            setattr(record, key, value)
        db.flush()
    for item in payload.occurrences:
        existing = db.execute(select(PhytochemicalOccurrence).where(
            PhytochemicalOccurrence.record_id == record.id,
            PhytochemicalOccurrence.provider == provider,
            PhytochemicalOccurrence.provider_occurrence_id == item.provider_occurrence_id,
        )).scalar_one_or_none()
        occurrence_values = item.model_dump(exclude={"provenance"})
        occurrence_values.update(record_id=record.id, provider=provider, provenance_json=item.provenance)
        if existing is None:
            db.add(PhytochemicalOccurrence(**occurrence_values))
        else:
            for key, value in occurrence_values.items():
                setattr(existing, key, value)
    db.commit()
    return {"id": record.id, "provider": record.provider, "provider_record_id": record.provider_record_id, "occurrences_saved": len(payload.occurrences), "redistribution_allowed": record.redistribution_allowed}


@router.get("/records")
def search_catalog(
    q: str = Query(default="", max_length=300),
    botanical_name: str = Query(default="", max_length=300),
    formula: str = Query(default="", max_length=120),
    provider: str = Query(default="", max_length=100),
    molecular_weight_min: float | None = Query(default=None, ge=0, le=100000),
    molecular_weight_max: float | None = Query(default=None, ge=0, le=100000),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=1000000),
    db: Session = Depends(get_db),
) -> dict:
    if molecular_weight_min is not None and molecular_weight_max is not None and molecular_weight_min > molecular_weight_max:
        raise HTTPException(status_code=422, detail="Minimum molecular weight must not exceed maximum.")
    statement = select(PhytochemicalRecord).where(
        PhytochemicalRecord.redistribution_allowed.is_(True),
        PhytochemicalRecord.commercial_use.is_(True),
        PhytochemicalRecord.structure_validation_status != "invalid",
    )
    if q.strip():
        term = q.strip()
        statement = statement.where(or_(
            PhytochemicalRecord.name.ilike(f"{term}%"),
            PhytochemicalRecord.inchikey == term.upper(),
            PhytochemicalRecord.provider_record_id == term,
            PhytochemicalRecord.canonical_smiles == term,
        ))
    if formula.strip():
        statement = statement.where(PhytochemicalRecord.molecular_formula.ilike(formula.strip()))
    if provider.strip():
        statement = statement.where(PhytochemicalRecord.provider == provider.strip())
    if molecular_weight_min is not None:
        statement = statement.where(PhytochemicalRecord.molecular_weight >= molecular_weight_min)
    if molecular_weight_max is not None:
        statement = statement.where(PhytochemicalRecord.molecular_weight <= molecular_weight_max)
    if botanical_name.strip():
        statement = statement.join(PhytochemicalOccurrence, PhytochemicalOccurrence.record_id == PhytochemicalRecord.id).where(PhytochemicalOccurrence.botanical_name.ilike(f"{botanical_name.strip()}%"))
    rows = db.execute(
        statement.distinct().order_by(PhytochemicalRecord.name, PhytochemicalRecord.provider)
        .offset(offset).limit(limit + 1)
    ).scalars().all()
    has_more = len(rows) > limit
    rows = rows[:limit]
    record_ids = [row.id for row in rows]
    occurrences_by_record: dict[str, list[PhytochemicalOccurrence]] = {record_id: [] for record_id in record_ids}
    activities_by_record: dict[str, list[PhytochemicalActivity]] = {record_id: [] for record_id in record_ids}
    occurrence_counts: dict[str, int] = {}
    activity_counts: dict[str, int] = {}
    if record_ids:
        occurrence_counts = dict(db.execute(select(PhytochemicalOccurrence.record_id, func.count())
            .where(PhytochemicalOccurrence.record_id.in_(record_ids)).group_by(PhytochemicalOccurrence.record_id)).all())
        activity_counts = dict(db.execute(select(PhytochemicalActivity.record_id, func.count())
            .where(PhytochemicalActivity.record_id.in_(record_ids)).group_by(PhytochemicalActivity.record_id)).all())
        occurrence_ranked = select(
            PhytochemicalOccurrence.id.label("occurrence_id"),
            func.row_number().over(partition_by=PhytochemicalOccurrence.record_id,
                                   order_by=PhytochemicalOccurrence.id).label("evidence_rank"),
        ).where(PhytochemicalOccurrence.record_id.in_(record_ids)).subquery()
        occurrence_rows = db.execute(select(PhytochemicalOccurrence).join(
            occurrence_ranked, occurrence_ranked.c.occurrence_id == PhytochemicalOccurrence.id
        ).where(occurrence_ranked.c.evidence_rank <= 20)).scalars().all()
        for occurrence in occurrence_rows:
            occurrences_by_record[occurrence.record_id].append(occurrence)
        activity_ranked = select(
            PhytochemicalActivity.id.label("activity_id"),
            func.row_number().over(partition_by=PhytochemicalActivity.record_id,
                                   order_by=PhytochemicalActivity.id).label("evidence_rank"),
        ).where(PhytochemicalActivity.record_id.in_(record_ids)).subquery()
        activity_rows = db.execute(select(PhytochemicalActivity).join(
            activity_ranked, activity_ranked.c.activity_id == PhytochemicalActivity.id
        ).where(activity_ranked.c.evidence_rank <= 20)).scalars().all()
        for activity in activity_rows:
            activities_by_record[activity.record_id].append(activity)
    items = []
    for row in rows:
        items.append({"id": row.id, "name": row.name, "canonical_smiles": row.canonical_smiles,
                      "structure_validation_status": row.structure_validation_status,
                      "inchikey": row.inchikey,
                      "molecular_formula": row.molecular_formula, "molecular_weight": float(row.molecular_weight) if row.molecular_weight is not None else None,
                      "provider": row.provider, "provider_record_id": row.provider_record_id, "provider_version": row.provider_version,
                      "license_id": row.license_id, "attribution": row.attribution, "provenance": row.provenance_json,
                      "occurrences": [{"botanical_name": o.botanical_name, "taxon_id": o.taxon_id, "plant_part": o.plant_part,
                                       "geographic_context": o.geographic_context, "evidence_reference": o.evidence_reference,
                                       "provider": o.provider, "provenance": o.provenance_json} for o in occurrences_by_record[row.id]],
                      "activities": [{"activity_name": a.activity_name, "dosage_or_observation": a.dosage_or_observation,
                                      "evidence_reference": a.evidence_reference, "evidence_status": a.evidence_status,
                                      "provider": a.provider, "provenance": a.provenance_json} for a in activities_by_record[row.id]],
                      "occurrence_count": occurrence_counts.get(row.id, 0),
                      "occurrences_truncated": occurrence_counts.get(row.id, 0) > len(occurrences_by_record[row.id]),
                      "activity_count": activity_counts.get(row.id, 0),
                      "activities_truncated": activity_counts.get(row.id, 0) > len(activities_by_record[row.id])})
    return {"items": items, "limit": limit, "offset": offset, "returned": len(items),
            "has_more": has_more, "next_offset": offset + len(items) if has_more else None,
            "scope": "commercially_usable_and_redistributable_source_records_only"}
