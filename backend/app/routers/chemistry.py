from datetime import datetime
import gzip
import hashlib
from io import BytesIO
import math
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import desc, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import get_current_user
from app.models import CompoundRecord, User
from app.services.bioinformatics import MAX_FASTQ_BYTES, MAX_SANGER_AB1_BYTES, analyze_fastq_quality, analyze_sanger_ab1, analyze_sequence, analyze_small_variant_vcf, global_align, local_align
from app.services.multiomics import integrate_processed_omics
from app.services.pathway_enrichment import analyze_gene_set_enrichment
from app.services.differential_statistics import MAX_CELLS as MAX_DIFFERENTIAL_CELLS, MAX_FEATURES as MAX_DIFFERENTIAL_FEATURES, MAX_SAMPLES as MAX_DIFFERENTIAL_SAMPLES, analyze_one_way_anova, analyze_two_group_tests
from app.services.chemistry import calculate_chemistry_descriptors, similarity_search, substructure_search
from app.services.compound_import import MAX_COMPOUND_IMPORT_BYTES, parse_compound_library_csv
from app.services.openbabel_identity import OpenBabelIdentityError, analyze_smiles_identity


router = APIRouter(prefix="/chemistry", tags=["cheminformatics"])
MAX_COMPOUND_LIBRARY_ENTRIES = 500


class CompoundInput(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    smiles: str = Field(min_length=1, max_length=4000)


class SimilarityRequest(BaseModel):
    query_smiles: str = Field(min_length=1, max_length=4000)
    compounds: list[CompoundInput] = Field(min_length=1, max_length=500)
    limit: int = Field(default=50, ge=1, le=500)


class SubstructureRequest(BaseModel):
    smarts: str = Field(min_length=1, max_length=4000)
    compounds: list[CompoundInput] = Field(min_length=1, max_length=500)
    limit: int = Field(default=50, ge=1, le=500)


class DescriptorRequest(BaseModel):
    smiles: str = Field(min_length=1, max_length=4000)


class StructureIdentityRequest(BaseModel):
    smiles: str = Field(min_length=1, max_length=4000)


class SequenceAnalysisRequest(BaseModel):
    sequence: str = Field(min_length=1, max_length=5512)
    molecule_type: str = Field(pattern="^(dna|rna|protein)$")


class SequenceAlignmentRequest(BaseModel):
    sequence_1: str = Field(min_length=1, max_length=5512)
    sequence_2: str = Field(min_length=1, max_length=5512)
    molecule_type: str = Field(pattern="^(dna|rna|protein)$")
    alignment_type: Literal["global", "local"] = "global"


class FastqQualityRequest(BaseModel):
    fastq_text: str = Field(min_length=1, max_length=2 * 1024 * 1024)


class VariantVcfRequest(BaseModel):
    vcf_text: str = Field(min_length=1, max_length=2 * 1024 * 1024)
    reference_sequence: str = Field(min_length=1, max_length=201_024)
    contig: str | None = Field(default=None, min_length=1, max_length=100)


class ProcessedOmicsLayer(BaseModel):
    modality: str = Field(min_length=1, max_length=40)
    sample_ids: list[str] = Field(min_length=3, max_length=40)
    feature_ids: list[str] = Field(min_length=1, max_length=300)
    values: list[list[float]] = Field(min_length=3, max_length=40)


class ProcessedOmicsIntegrationRequest(BaseModel):
    layers: list[ProcessedOmicsLayer] = Field(min_length=2, max_length=6)


DifferentialMatrixRow = Annotated[list[float], Field(min_length=1, max_length=MAX_DIFFERENTIAL_FEATURES)]


class DifferentialAnalysisRequest(BaseModel):
    sample_ids: list[Annotated[str, Field(min_length=1, max_length=80)]] = Field(min_length=4, max_length=MAX_DIFFERENTIAL_SAMPLES)
    group_labels: list[Annotated[str, Field(min_length=1, max_length=80)]] = Field(min_length=4, max_length=MAX_DIFFERENTIAL_SAMPLES)
    feature_ids: list[Annotated[str, Field(min_length=1, max_length=120)]] = Field(min_length=1, max_length=MAX_DIFFERENTIAL_FEATURES)
    values: list[DifferentialMatrixRow] = Field(min_length=4, max_length=MAX_DIFFERENTIAL_SAMPLES)
    method: Literal["one_way_anova", "welch_t", "paired_t"] = "one_way_anova"
    pair_ids: list[Annotated[str, Field(min_length=1, max_length=80)]] | None = Field(default=None, max_length=MAX_DIFFERENTIAL_SAMPLES)


class GeneSetEnrichmentRequest(BaseModel):
    selected_genes: list[str] = Field(min_length=1, max_length=1000)
    universe: list[str] = Field(min_length=3, max_length=5000)
    gene_sets: dict[str, list[str]] = Field(min_length=1, max_length=200)


class CompoundLibraryCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    smiles: str = Field(min_length=1, max_length=4000)
    source: str = Field(default="manual", max_length=100)
    source_identifier: str = Field(default="", max_length=120)


class CompoundLibraryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: int
    name: str
    input_smiles: str
    canonical_smiles: str
    source: str
    source_identifier: str
    descriptor_json: dict
    created_at: datetime


@router.post("/descriptors")
def chemistry_descriptors(payload: DescriptorRequest, user: User = Depends(get_current_user)) -> dict:
    return calculate_chemistry_descriptors(payload.smiles)


@router.post("/structure/identity")
def chemistry_structure_identity(
    payload: StructureIdentityRequest,
    user: User = Depends(get_current_user),
) -> dict:
    try:
        return analyze_smiles_identity(payload.smiles)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except OpenBabelIdentityError as exc:
        status_code = status.HTTP_503_SERVICE_UNAVAILABLE if exc.unavailable else status.HTTP_422_UNPROCESSABLE_ENTITY
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc


@router.post("/sequence/analyze")
def analyze_biological_sequence(
    payload: SequenceAnalysisRequest,
    user: User = Depends(get_current_user),
) -> dict:
    try:
        return analyze_sequence(payload.sequence, payload.molecule_type)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/sequence/align")
def align_biological_sequences(
    payload: SequenceAlignmentRequest,
    user: User = Depends(get_current_user),
) -> dict:
    try:
        aligner = local_align if payload.alignment_type == "local" else global_align
        return aligner(payload.sequence_1, payload.sequence_2, payload.molecule_type)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/sequence/fastq-quality")
def analyze_fastq_quality_route(
    payload: FastqQualityRequest,
    user: User = Depends(get_current_user),
) -> dict:
    try:
        return analyze_fastq_quality(payload.fastq_text)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/sequence/fastq-file-quality")
async def analyze_fastq_file_quality_route(
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
) -> dict:
    """Analyze one bounded FASTQ/FQ file in memory; uploaded inputs are not retained."""
    filename = (file.filename or "").lower()
    compressed = filename.endswith((".fastq.gz", ".fq.gz"))
    if len(filename) > 255:
        await file.close()
        raise HTTPException(status_code=400, detail="FASTQ filename exceeds the 255-character limit.")
    if not filename.endswith((".fastq", ".fq", ".fastq.gz", ".fq.gz")):
        await file.close()
        raise HTTPException(status_code=415, detail="Upload a .fastq, .fq, .fastq.gz, or .fq.gz file.")
    try:
        compressed_bytes = await file.read(MAX_FASTQ_BYTES + 1)
        if len(compressed_bytes) > MAX_FASTQ_BYTES:
            raise HTTPException(status_code=413, detail="FASTQ upload exceeds the 2 MiB compressed input limit.")
        if compressed:
            try:
                with gzip.GzipFile(fileobj=BytesIO(compressed_bytes), mode="rb") as stream:
                    expanded = bytearray()
                    while chunk := stream.read(64 * 1024):
                        expanded.extend(chunk)
                        if len(expanded) > MAX_FASTQ_BYTES:
                            raise HTTPException(status_code=413, detail="FASTQ expands beyond the 2 MiB analysis limit.")
                payload = bytes(expanded)
            except HTTPException:
                raise
            except (OSError, EOFError, gzip.BadGzipFile):
                raise HTTPException(status_code=422, detail="Compressed FASTQ is malformed or truncated.") from None
        else:
            payload = compressed_bytes
        try:
            text = payload.decode("ascii", errors="strict")
        except UnicodeDecodeError:
            raise HTTPException(status_code=422, detail="FASTQ upload must contain ASCII sequence and quality characters.") from None
        try:
            result = analyze_fastq_quality(text)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        safe_name = (file.filename or "fastq").replace("\\", "/").rsplit("/", 1)[-1]
        result["input"] = {"filename": safe_name, "compressed_gzip": compressed, "retained": False}
        return result
    finally:
        await file.close()


@router.post("/sequence/sanger-ab1")
async def analyze_sanger_ab1_route(
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
) -> dict:
    """Extract bounded base-call/chromatogram data from one AB1 file in memory."""
    filename = (file.filename or "").lower()
    if len(filename) > 255:
        await file.close()
        raise HTTPException(status_code=400, detail="Sanger filename exceeds the 255-character limit.")
    if not filename.endswith((".ab1", ".abi")):
        await file.close()
        raise HTTPException(status_code=415, detail="Upload an ABI/AB1 chromatogram file.")
    try:
        raw = await file.read(MAX_SANGER_AB1_BYTES + 1)
        if len(raw) > MAX_SANGER_AB1_BYTES:
            raise HTTPException(status_code=413, detail="AB1 upload exceeds the 25 MiB analysis limit.")
        try:
            result = analyze_sanger_ab1(raw)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        safe_name = (file.filename or "chromatogram.ab1").replace("\\", "/").rsplit("/", 1)[-1]
        result["input"] = {"filename": safe_name, "retained": False}
        return result
    finally:
        await file.close()


@router.post("/genomics/variants/validate-vcf")
def validate_small_variant_vcf_route(
    payload: VariantVcfRequest,
    user: User = Depends(get_current_user),
) -> dict:
    """Validate bounded VCF SNVs against a researcher-supplied reference excerpt."""
    try:
        return analyze_small_variant_vcf(payload.vcf_text, payload.reference_sequence, payload.contig)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/omics/integrate")
def integrate_processed_omics_route(
    payload: ProcessedOmicsIntegrationRequest,
    user: User = Depends(get_current_user),
) -> dict:
    """Explore matched, researcher-supplied processed matrices; raw omics processing is out of scope."""
    return integrate_processed_omics([layer.model_dump() for layer in payload.layers])


@router.post("/omics/differential")
def analyze_processed_differential_route(
    payload: DifferentialAnalysisRequest,
    user: User = Depends(get_current_user),
) -> dict:
    """Run bounded per-feature ANOVA or two-group t tests on processed values."""
    try:
        if payload.method in {"welch_t", "paired_t"}:
            return analyze_two_group_tests(
                payload.sample_ids, payload.group_labels, payload.feature_ids, payload.values,
                test="paired" if payload.method == "paired_t" else "welch",
                pair_ids=payload.pair_ids,
            )
        return analyze_one_way_anova(
            payload.sample_ids, payload.group_labels, payload.feature_ids, payload.values,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ArithmeticError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/systems-biology/enrichment")
def gene_set_enrichment_route(
    payload: GeneSetEnrichmentRequest,
    user: User = Depends(get_current_user),
) -> dict:
    """Run bounded enrichment on researcher-supplied identifiers and gene sets."""
    return analyze_gene_set_enrichment(payload.selected_genes, payload.universe, payload.gene_sets)


@router.post("/similarity")
def chemistry_similarity(payload: SimilarityRequest, user: User = Depends(get_current_user)) -> dict:
    compounds = [compound.model_dump() for compound in payload.compounds]
    return similarity_search(payload.query_smiles, compounds, limit=payload.limit)


@router.post("/substructure")
def chemistry_substructure(payload: SubstructureRequest, user: User = Depends(get_current_user)) -> dict:
    compounds = [compound.model_dump() for compound in payload.compounds]
    return substructure_search(payload.smarts, compounds, limit=payload.limit)


@router.get("/screen")
def screen_compound_library(
    min_molecular_weight: float | None = Query(default=None, ge=0, le=5000),
    max_molecular_weight: float | None = Query(default=None, gt=0, le=5000),
    max_logp: float | None = Query(default=None, ge=-20, le=50),
    max_tpsa: float | None = Query(default=None, ge=0, le=2000),
    max_h_bond_donors: int | None = Query(default=None, ge=0, le=100),
    max_h_bond_acceptors: int | None = Query(default=None, ge=0, le=100),
    max_rotatable_bonds: int | None = Query(default=None, ge=0, le=200),
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """Filter saved compounds using explicit descriptor thresholds, not predictive ADMET."""
    if all(value is None for value in (
        min_molecular_weight, max_molecular_weight, max_logp, max_tpsa,
        max_h_bond_donors, max_h_bond_acceptors, max_rotatable_bonds,
    )):
        raise HTTPException(status_code=400, detail="At least one screening threshold is required")
    if min_molecular_weight is not None and max_molecular_weight is not None and min_molecular_weight > max_molecular_weight:
        raise HTTPException(status_code=422, detail="Minimum molecular weight must not exceed maximum")

    filters = {
        "min_molecular_weight_g_mol": min_molecular_weight,
        "max_molecular_weight_g_mol": max_molecular_weight,
        "max_logp": max_logp,
        "max_tpsa_angstrom2": max_tpsa,
        "max_h_bond_donors": max_h_bond_donors,
        "max_h_bond_acceptors": max_h_bond_acceptors,
        "max_rotatable_bonds": max_rotatable_bonds,
    }
    rows = db.execute(
        select(CompoundRecord)
        .where(CompoundRecord.user_id == user.id)
        .order_by(desc(CompoundRecord.created_at), CompoundRecord.id)
        .limit(500)
    ).scalars().all()
    selected = []
    for row in rows:
        descriptors = row.descriptor_json or {}
        values = {
            "molecular_weight_g_mol": descriptors.get("molecular_weight_g_mol"),
            "logp": descriptors.get("logp"),
            "tpsa_angstrom2": descriptors.get("tpsa_angstrom2"),
            "h_bond_donors": descriptors.get("h_bond_donors"),
            "h_bond_acceptors": descriptors.get("h_bond_acceptors"),
            "rotatable_bonds": descriptors.get("rotatable_bonds"),
        }
        checks = []
        for field, bound in filters.items():
            if bound is None:
                continue
            descriptor = field.removeprefix("min_").removeprefix("max_")
            actual = values.get(descriptor)
            if (
                not isinstance(actual, (int, float))
                or isinstance(actual, bool)
                or not math.isfinite(actual)
            ):
                checks.append(False)
            elif field.startswith("min_"):
                checks.append(actual >= bound)
            else:
                checks.append(actual <= bound)
        if checks and all(checks):
            selected.append({
                "id": row.id,
                "name": row.name,
                "canonical_smiles": row.canonical_smiles,
                "source": row.source,
                "source_identifier": row.source_identifier,
                "descriptors": values,
            })
    matched_count = len(selected)
    selected = selected[:limit]
    return {
        "filters": {key: value for key, value in filters.items() if value is not None},
        "matched_count": matched_count,
        "returned_count": len(selected),
        "results": selected,
        "method": {
            "type": "explicit descriptor threshold filtering",
            "software": "stored RDKit descriptors",
            "limitations": "This is deterministic property filtering, not an ADMET, toxicity, efficacy, or target-binding prediction. Compounds without required stored descriptors do not match.",
        },
    }


@router.post("/library", response_model=CompoundLibraryOut, status_code=status.HTTP_201_CREATED)
def save_compound(
    payload: CompoundLibraryCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> CompoundRecord:
    count = db.execute(
        select(func.count(CompoundRecord.id)).where(CompoundRecord.user_id == user.id)
    ).scalar_one()
    if count >= MAX_COMPOUND_LIBRARY_ENTRIES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Compound library limit reached ({MAX_COMPOUND_LIBRARY_ENTRIES} records).",
        )
    descriptors = calculate_chemistry_descriptors(payload.smiles)
    row = CompoundRecord(
        user_id=user.id,
        name=payload.name.strip(),
        input_smiles=payload.smiles.strip(),
        canonical_smiles=descriptors["canonical_smiles"],
        source=payload.source.strip() or "manual",
        source_identifier=payload.source_identifier.strip(),
        descriptor_json=descriptors,
    )
    db.add(row)
    try:
        db.commit()
        db.refresh(row)
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This named structure is already in your compound library.",
        ) from exc
    return row


@router.post("/library/import", status_code=status.HTTP_200_OK)
async def import_compound_library_csv(
    library_file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """Import a bounded CSV library, calculating descriptors and reporting every row outcome."""
    if Path(library_file.filename or "").suffix.casefold() != ".csv":
        raise HTTPException(status_code=400, detail="Upload a .csv compound library.")
    content = await library_file.read(MAX_COMPOUND_IMPORT_BYTES + 1)
    input_hash = hashlib.sha256(content).hexdigest()
    candidates, failures = parse_compound_library_csv(content)

    current_count = db.scalar(
        select(func.count(CompoundRecord.id)).where(CompoundRecord.user_id == user.id)
    ) or 0
    candidate_smiles = {item["canonical_smiles"] for item in candidates}
    existing_rows = db.execute(
        select(CompoundRecord.canonical_smiles, CompoundRecord.id).where(
            CompoundRecord.user_id == user.id,
            CompoundRecord.canonical_smiles.in_(candidate_smiles),
        )
    ).all() if candidate_smiles else []
    existing = {canonical: record_id for canonical, record_id in existing_rows}
    seen_batch: dict[str, int] = {}
    duplicates: list[dict] = []
    accepted: list[CompoundRecord] = []
    inserted_rows: list[int] = []
    available = max(0, MAX_COMPOUND_LIBRARY_ENTRIES - int(current_count))

    for candidate in candidates:
        canonical = candidate["canonical_smiles"]
        if canonical in existing:
            duplicates.append({"row": candidate["row"], "name": candidate["name"], "reason": "Canonical structure already exists in this user's library.", "existing_id": existing[canonical]})
            continue
        if canonical in seen_batch:
            duplicates.append({"row": candidate["row"], "name": candidate["name"], "reason": "Canonical structure duplicates an earlier row in this import.", "first_row": seen_batch[canonical]})
            continue
        seen_batch[canonical] = candidate["row"]
        if len(accepted) >= available:
            failures.append({"row": candidate["row"], "name": candidate["name"], "reason": f"Owner compound-library limit reached ({MAX_COMPOUND_LIBRARY_ENTRIES} records)."})
            continue
        accepted.append(CompoundRecord(
            user_id=user.id,
            name=candidate["name"],
            input_smiles=candidate["input_smiles"],
            canonical_smiles=canonical,
            source=candidate["source"],
            source_identifier=candidate["source_identifier"],
            descriptor_json=candidate["descriptor_json"],
        ))
        inserted_rows.append(candidate["row"])

    if accepted:
        db.add_all(accepted)
        try:
            db.commit()
        except IntegrityError as exc:
            db.rollback()
            raise HTTPException(status_code=409, detail="Compound library changed during import; reload it and retry the CSV.") from exc
        for row in accepted:
            db.refresh(row)

    imported = [
        {"row": row_number, "id": row.id, "name": row.name, "canonical_smiles": row.canonical_smiles}
        for row_number, row in zip(inserted_rows, accepted, strict=True)
    ]
    failure_count = len(failures)
    return {
        "status": "imported" if imported and not failures and not duplicates else "partial" if imported else "no_compounds_imported",
        "input_sha256": input_hash,
        "imported_count": len(imported),
        "duplicate_count": len(duplicates),
        "failed_count": failure_count,
        "imported": imported,
        "duplicates": duplicates,
        "failures": failures,
        "method": {
            "software": "RDKit core descriptors",
            "limitations": "SMILES are sanitized and descriptors are calculated before persistence. This import performs no target-binding, potency, safety, or clinical ADMET prediction.",
        },
    }


@router.get("/library", response_model=list[CompoundLibraryOut])
def list_compounds(
    search: str = Query(default="", max_length=200),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[CompoundRecord]:
    statement = select(CompoundRecord).where(CompoundRecord.user_id == user.id)
    if search.strip():
        term = f"%{search.strip()}%"
        statement = statement.where(
            CompoundRecord.name.ilike(term) | CompoundRecord.canonical_smiles.ilike(term)
        )
    return db.execute(statement.order_by(desc(CompoundRecord.created_at), CompoundRecord.id).limit(500)).scalars().all()


@router.get("/library/{compound_id}", response_model=CompoundLibraryOut)
def get_compound(
    compound_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> CompoundRecord:
    row = db.get(CompoundRecord, compound_id)
    if row is None or row.user_id != user.id:
        raise HTTPException(status_code=404, detail="Compound record not found")
    return row


@router.delete("/library/{compound_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_compound(
    compound_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> None:
    row = db.get(CompoundRecord, compound_id)
    if row is None or row.user_id != user.id:
        raise HTTPException(status_code=404, detail="Compound record not found")
    db.delete(row)
    db.commit()
from datetime import datetime

