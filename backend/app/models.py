import enum
import uuid
from decimal import Decimal
from datetime import date, datetime, timezone

from sqlalchemy import BigInteger, Boolean, CheckConstraint, Date, DateTime, Enum, ForeignKey, Index, Integer, JSON, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Plan(str, enum.Enum):
    free = "free"
    pro = "pro"
    lab = "lab"
    enterprise = "enterprise"


class JobStatus(str, enum.Enum):
    queued = "queued"
    running = "running"
    completed = "completed"
    failed = "failed"
    canceled = "canceled"


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True, nullable=False)
    full_name: Mapped[str] = mapped_column(String(160), default="")
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    plan: Mapped[Plan] = mapped_column(Enum(Plan), default=Plan.free, nullable=False)
    stripe_customer_id: Mapped[str] = mapped_column(String(255), default="")
    stripe_subscription_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    stripe_subscription_event_created: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    jobs: Mapped[list["DockingJob"]] = relationship(back_populates="owner", cascade="all, delete-orphan")
    vaccine_projects: Mapped[list["VaccineProject"]] = relationship(
        back_populates="owner",
        cascade="all, delete-orphan",
    )
    compound_records: Mapped[list["CompoundRecord"]] = relationship(
        back_populates="owner",
        cascade="all, delete-orphan",
    )


class DockingJob(Base):
    __tablename__ = "docking_jobs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    protein_name: Mapped[str] = mapped_column(String(255), nullable=False)
    ligand_name: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[JobStatus] = mapped_column(Enum(JobStatus), default=JobStatus.queued, nullable=False, index=True)
    input_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    result_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    error_message: Mapped[str] = mapped_column(Text, default="")
    work_dir: Mapped[str] = mapped_column(String(1024), nullable=False)
    pose_path: Mapped[str] = mapped_column(String(1024), default="")
    report_path: Mapped[str] = mapped_column(String(1024), default="")
    log_path: Mapped[str] = mapped_column(String(1024), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    owner: Mapped[User] = relationship(back_populates="jobs")


class ScientificResourceLease(Base):
    """Persistent singleton lease serializing heavy jobs across API workers."""

    __tablename__ = "scientific_resource_leases"

    slot_name: Mapped[str] = mapped_column(String(40), primary_key=True)
    job_id: Mapped[str | None] = mapped_column(String(36), nullable=True, unique=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class ScientificExecutionJob(Base):
    """Owner-scoped durable queue entries for bounded scientific operations."""

    __tablename__ = "scientific_execution_jobs"
    __table_args__ = (
        CheckConstraint("status IN ('queued', 'running', 'completed', 'failed', 'cancelled')", name="ck_scientific_execution_job_status"),
        CheckConstraint("operation IN ('mm_minimize', 'qsar_fit')", name="ck_scientific_execution_job_operation"),
        Index("ix_scientific_execution_jobs_queue", "status", "priority", "created_at"),
        Index("ix_scientific_execution_jobs_owner", "owner_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    operation: Mapped[str] = mapped_column(String(40), nullable=False)
    priority: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="queued", nullable=False)
    input_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    result_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error_message: Mapped[str] = mapped_column(Text, default="", nullable=False)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ScientificStorageReservation(Base):
    """Persistent storage budget held by an admitted heavy scientific job."""

    __tablename__ = "scientific_storage_reservations"
    __table_args__ = (
        CheckConstraint("reserved_bytes >= 0", name="ck_scientific_storage_reservation_bytes"),
        Index("ix_scientific_storage_reservations_owner", "owner_id", "created_at"),
    )

    job_id: Mapped[str] = mapped_column(ForeignKey("scientific_execution_jobs.id", ondelete="CASCADE"), primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    reserved_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class StorageAdmissionMutex(Base):
    """Singleton row used to serialize cross-worker storage admissions."""

    __tablename__ = "storage_admission_mutex"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class StorageWriteReservation(Base):
    """Short-lived persistent capacity held while an application write is in flight."""

    __tablename__ = "storage_write_reservations"
    __table_args__ = (
        CheckConstraint("reserved_bytes > 0", name="ck_storage_write_reservation_positive_bytes"),
        CheckConstraint("retention_mode IS NULL OR retention_mode IN ('temporary', 'cached', 'archive')", name="ck_storage_write_reservation_mode"),
        Index("ix_storage_write_reservations_expiry", "expires_at"),
        Index("ix_storage_write_reservations_owner_mode", "owner_id", "retention_mode", "expires_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    retention_mode: Mapped[str | None] = mapped_column(String(20), nullable=True)
    purpose: Mapped[str] = mapped_column(String(80), nullable=False)
    reserved_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ScientificDataPolicy(Base):
    __tablename__ = "scientific_data_policies"
    __table_args__ = (CheckConstraint("retention_mode IN ('temporary', 'cached', 'archive')", name="ck_scientific_data_policy_mode"),)

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    retention_mode: Mapped[str] = mapped_column(String(20), default="temporary", nullable=False)
    cache_retention_days: Mapped[int] = mapped_column(Integer, default=7, nullable=False)
    archive_quota_bytes: Mapped[int] = mapped_column(BigInteger, default=10 * 1024**3, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class ScientificDataArtifact(Base):
    __tablename__ = "scientific_data_artifacts"
    __table_args__ = (
        CheckConstraint("retention_mode IN ('temporary', 'cached', 'archive')", name="ck_scientific_data_artifact_mode"),
        CheckConstraint("size_bytes >= 0", name="ck_scientific_data_artifact_size"),
        Index("ix_scientific_data_artifact_owner_created", "user_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    provider: Mapped[str] = mapped_column(String(80), nullable=False)
    source_identifier: Mapped[str] = mapped_column(String(120), nullable=False)
    source_url: Mapped[str] = mapped_column(String(2048), nullable=False)
    relative_path: Mapped[str] = mapped_column(String(512), nullable=False)
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    retention_mode: Mapped[str] = mapped_column(String(20), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    active_job_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class QSARModel(Base):
    """Owner-scoped, reproducible scaffold-split QSAR regression model."""

    __tablename__ = "qsar_models"
    __table_args__ = (Index("ix_qsar_models_owner_created", "user_id", "created_at"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    endpoint: Mapped[str] = mapped_column(String(20), nullable=False)
    dataset_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    model_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    metrics_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class ScreeningCampaign(Base):
    """Owner-scoped, resumable screening request with explicit review gates."""

    __tablename__ = "screening_campaigns"
    __table_args__ = (
        CheckConstraint("status IN ('awaiting_approval', 'queued', 'running', 'paused', 'completed', 'completed_with_failures', 'failed', 'canceled')", name="ck_screening_campaign_status"),
        CheckConstraint("execution_cursor >= 0", name="ck_screening_campaign_cursor"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="awaiting_approval", nullable=False, index=True)
    source_job_id: Mapped[str] = mapped_column(ForeignKey("docking_jobs.id", ondelete="RESTRICT"), nullable=False, index=True)
    target_review_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    compound_ids_json: Mapped[list] = mapped_column(JSON, nullable=False)
    parameters_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    resource_estimate_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    resource_approval_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    execution_cursor: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    worker_id: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    cancellation_requested: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class ScreeningCampaignItem(Base):
    """One lazily dispatched target/compound pair linked to an ordinary docking job."""

    __tablename__ = "screening_campaign_items"
    __table_args__ = (
        UniqueConstraint("campaign_id", "compound_id", name="uq_screening_campaign_compound"),
        CheckConstraint("status IN ('queued', 'running', 'completed', 'failed', 'canceled')", name="ck_screening_campaign_item_status"),
        CheckConstraint("attempt >= 0", name="ck_screening_campaign_item_attempt"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    campaign_id: Mapped[str] = mapped_column(ForeignKey("screening_campaigns.id", ondelete="CASCADE"), nullable=False, index=True)
    compound_id: Mapped[str | None] = mapped_column(ForeignKey("compound_records.id", ondelete="RESTRICT"), nullable=True, index=True)
    structure_name: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    structure_input: Mapped[str] = mapped_column(Text, default="", nullable=False)
    structure_format: Mapped[str] = mapped_column(String(20), default="", nullable=False)
    structure_validation_status: Mapped[str] = mapped_column(String(60), default="not_supplied", nullable=False)
    job_id: Mapped[str | None] = mapped_column(ForeignKey("docking_jobs.id", ondelete="SET NULL"), nullable=True, unique=True)
    status: Mapped[str] = mapped_column(String(16), default="queued", nullable=False, index=True)
    attempt: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error_message: Mapped[str] = mapped_column(Text, default="", nullable=False)
    result_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class DiscoveryCandidateReview(Base):
    """Owner-scoped hit/lead/optimization review record with explicit lineage."""

    __tablename__ = "discovery_candidate_reviews"
    __table_args__ = (
        CheckConstraint("stage IN ('hit', 'lead', 'optimization')", name="ck_discovery_candidate_stage"),
        CheckConstraint("decision IN ('pending', 'accepted', 'hold', 'rejected')", name="ck_discovery_candidate_decision"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    stage: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    compound_id: Mapped[str | None] = mapped_column(ForeignKey("compound_records.id", ondelete="RESTRICT"), nullable=True, index=True)
    structure_name: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    structure_input: Mapped[str] = mapped_column(Text, default="", nullable=False)
    structure_format: Mapped[str] = mapped_column(String(20), default="", nullable=False)
    structure_validation_status: Mapped[str] = mapped_column(String(60), default="not_supplied", nullable=False)
    campaign_id: Mapped[str | None] = mapped_column(ForeignKey("screening_campaigns.id", ondelete="SET NULL"), nullable=True, index=True)
    campaign_item_id: Mapped[str | None] = mapped_column(ForeignKey("screening_campaign_items.id", ondelete="SET NULL"), nullable=True, index=True)
    rdplmi_project_id: Mapped[str | None] = mapped_column(ForeignKey("rdplmi_projects.id", ondelete="SET NULL"), nullable=True, index=True)
    rdplmi_candidate_id: Mapped[str | None] = mapped_column(String(240), nullable=True)
    parent_candidate_id: Mapped[str | None] = mapped_column(ForeignKey("discovery_candidate_reviews.id", ondelete="SET NULL"), nullable=True, index=True)
    decision: Mapped[str] = mapped_column(String(20), default="pending", nullable=False, index=True)
    evidence_class: Mapped[str] = mapped_column(String(40), nullable=False)
    evidence_reference: Mapped[str] = mapped_column(String(1000), default="", nullable=False)
    evidence_summary: Mapped[str] = mapped_column(Text, nullable=False)
    criteria_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    rationale: Mapped[str] = mapped_column(Text, nullable=False)
    provenance_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class CandidateAnalysisRun(Base):
    """Owner-scoped analysis of independently supplied assay rows."""
    __tablename__ = "candidate_analysis_runs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    stage: Mapped[str] = mapped_column(String(20), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    input_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    result_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class VaccineProject(Base):
    __tablename__ = "vaccine_projects"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    source_accession: Mapped[str] = mapped_column(String(80), default="")
    sequence: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(40), default="draft", nullable=False, index=True)
    config_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    result_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    report_path: Mapped[str] = mapped_column(String(1024), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utcnow,
        onupdate=utcnow,
        nullable=False,
    )

    owner: Mapped[User] = relationship(back_populates="vaccine_projects")



class RDPLMIRecord(Base):
    """Owner-scoped, provenance-first RDPLMI research intake record."""

    __tablename__ = "rdplmi_records"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    knowledge_system: Mapped[str] = mapped_column(String(40), nullable=False)
    rare_disease_name: Mapped[str] = mapped_column(String(200), nullable=False)
    disease_identifier: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    botanical_name: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    plant_part: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    traditional_preparation: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    knowledge_context: Mapped[str] = mapped_column(Text, default="", nullable=False)
    compound_name: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    pubchem_cid: Mapped[int | None] = mapped_column(Integer, nullable=True)
    smiles: Mapped[str] = mapped_column(Text, default="", nullable=False)
    target_gene_symbol: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    target_uniprot_id: Mapped[str] = mapped_column(String(20), default="", nullable=False)
    structure_pdb_id: Mapped[str] = mapped_column(String(4), default="", nullable=False)
    evidence_type: Mapped[str] = mapped_column(String(50), nullable=False)
    source_title: Mapped[str] = mapped_column(String(300), nullable=False)
    source_url: Mapped[str] = mapped_column(String(2048), nullable=False)
    source_accession_or_doi: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    evidence_summary: Mapped[str] = mapped_column(Text, nullable=False)
    limitations: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class RDPLMIProject(Base):
    """Private, resumable RDPLMI discovery workspace owned by one user."""

    __tablename__ = "rdplmi_projects"
    __table_args__ = (
        CheckConstraint("status IN ('active', 'archived')", name="ck_rdplmi_project_status"),
        CheckConstraint("input_type IN ('rare_disease', 'disease', 'gene_symbol', 'protein_name', 'uniprot_accession', 'pdb_id', 'compound_name', 'smiles', 'botanical_name', 'unknown')", name="ck_rdplmi_project_input_type"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    objective: Mapped[str] = mapped_column(Text, default="", nullable=False)
    input_type: Mapped[str] = mapped_column(String(40), nullable=False)
    input_value: Mapped[str] = mapped_column(String(4000), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False)
    resolved_disease_identifier: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    resolved_disease_profile: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    external_data_consent: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    external_data_consent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    investigation_state: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class RDPLMIDiscoveryRun(Base):
    """Persist provider query provenance and returned literature metadata."""

    __tablename__ = "rdplmi_discovery_runs"
    __table_args__ = (
        CheckConstraint("status IN ('completed', 'empty', 'failed')", name="ck_rdplmi_discovery_run_status"),
        CheckConstraint("result_count >= 0", name="ck_rdplmi_discovery_result_count"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    project_id: Mapped[str] = mapped_column(ForeignKey("rdplmi_projects.id", ondelete="CASCADE"), nullable=False, index=True)
    provider: Mapped[str] = mapped_column(String(40), nullable=False)
    capability: Mapped[str] = mapped_column(String(60), nullable=False)
    query: Mapped[str] = mapped_column(String(300), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    result_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    results: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    provenance: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class RDPLMIProjectEvidence(Base):
    """Explicit link between a private discovery project and an owned intake record."""

    __tablename__ = "rdplmi_project_evidence"
    __table_args__ = (UniqueConstraint("project_id", "record_id", name="uq_rdplmi_project_evidence"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("rdplmi_projects.id", ondelete="CASCADE"), nullable=False, index=True)
    record_id: Mapped[str] = mapped_column(ForeignKey("rdplmi_records.id", ondelete="CASCADE"), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class CompoundRecord(Base):
    """Owner-scoped compound library entry with calculated structure provenance."""

    __tablename__ = "compound_records"
    __table_args__ = (
        UniqueConstraint("user_id", "name", "canonical_smiles", name="uq_compound_user_name_structure"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    input_smiles: Mapped[str] = mapped_column(Text, nullable=False)
    canonical_smiles: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(String(100), default="manual", nullable=False)
    source_identifier: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    descriptor_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    owner: Mapped[User] = relationship(back_populates="compound_records")


class PhytochemicalRecord(Base):
    """Shared source-backed natural-product identity; source records remain distinct."""

    __tablename__ = "phytochemical_records"
    __table_args__ = (UniqueConstraint("provider", "provider_record_id", name="uq_phyto_provider_record"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    name: Mapped[str] = mapped_column(String(300), nullable=False, index=True)
    canonical_smiles: Mapped[str] = mapped_column(Text, default="", nullable=False)
    structure_validation_status: Mapped[str] = mapped_column(String(20), default="unverified", nullable=False, index=True)
    inchikey: Mapped[str] = mapped_column(String(32), default="", nullable=False, index=True)
    molecular_formula: Mapped[str] = mapped_column(String(120), default="", nullable=False, index=True)
    molecular_weight: Mapped[Decimal | None] = mapped_column(Numeric(12, 5), nullable=True)
    provider: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    provider_record_id: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    provider_version: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    license_id: Mapped[str] = mapped_column(String(200), nullable=False)
    commercial_use: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    redistribution_allowed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    attribution: Mapped[str] = mapped_column(Text, default="", nullable=False)
    provenance_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class PhytochemicalOccurrence(Base):
    """A botanical occurrence is separate evidence and is never inferred from identity."""

    __tablename__ = "phytochemical_occurrences"
    __table_args__ = (UniqueConstraint("record_id", "provider", "provider_occurrence_id", name="uq_phyto_occurrence_source"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    record_id: Mapped[str] = mapped_column(ForeignKey("phytochemical_records.id", ondelete="CASCADE"), nullable=False, index=True)
    botanical_name: Mapped[str] = mapped_column(String(300), nullable=False, index=True)
    taxon_id: Mapped[str] = mapped_column(String(120), default="", nullable=False, index=True)
    plant_part: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    geographic_context: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    evidence_reference: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    provider: Mapped[str] = mapped_column(String(100), nullable=False)
    provider_occurrence_id: Mapped[str] = mapped_column(String(200), nullable=False)
    provenance_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class PhytochemicalActivity(Base):
    """Source-reported activity records, kept separate from chemical identity and efficacy claims."""

    __tablename__ = "phytochemical_activities"
    __table_args__ = (
        UniqueConstraint("record_id", "provider", "provider_activity_id", name="uq_phyto_activity_source"),
        Index("ix_phytochemical_activities_activity_name", "activity_name"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    record_id: Mapped[str] = mapped_column(ForeignKey("phytochemical_records.id", ondelete="CASCADE"), nullable=False, index=True)
    provider: Mapped[str] = mapped_column(String(100), nullable=False)
    provider_activity_id: Mapped[str] = mapped_column(String(200), nullable=False)
    activity_name: Mapped[str] = mapped_column(String(300), nullable=False)
    dosage_or_observation: Mapped[str] = mapped_column(Text, default="", nullable=False)
    evidence_reference: Mapped[str] = mapped_column(Text, default="", nullable=False)
    evidence_status: Mapped[str] = mapped_column(String(40), default="provider_reported", nullable=False)
    provenance_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

class StripeWebhookEvent(Base):
    """Minimal idempotency ledger for verified Stripe webhook event IDs."""

    __tablename__ = "stripe_webhook_events"

    event_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    event_type: Mapped[str] = mapped_column(String(255), nullable=False)
    event_created: Mapped[int | None] = mapped_column(Integer, nullable=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class ResearchSession(Base):
    """Owner-scoped AI research conversation and external-sharing consent state."""

    __tablename__ = "research_sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(200), default="Research conversation", nullable=False)
    external_data_consent: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    external_consent_provider: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    external_consent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class ResearchMessage(Base):
    """Bounded conversation content and provider usage provenance."""

    __tablename__ = "research_messages"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    session_id: Mapped[str] = mapped_column(ForeignKey("research_sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    provider: Mapped[str] = mapped_column(String(80), default="offline", nullable=False)
    model: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(40), default="research-v1", nullable=False)
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    evidence_ids: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    feedback_rating: Mapped[str | None] = mapped_column(String(20), nullable=True)
    feedback_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    feedback_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class ResearchAIRequest(Base):
    """Privacy-minimized lifecycle and usage audit for an assistant request."""

    __tablename__ = "research_ai_requests"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'succeeded', 'failed', 'provider_unavailable', 'consent_rejected', 'quota_rejected', 'persistence_failed')",
            name="ck_research_ai_request_status",
        ),
        UniqueConstraint("message_id", name="uq_research_ai_request_message"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    session_id: Mapped[str] = mapped_column(ForeignKey("research_sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    provider: Mapped[str] = mapped_column(String(80), nullable=False)
    model: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(40), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="pending", nullable=False)
    error_code: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    input_rate_usd_per_million: Mapped[Decimal | None] = mapped_column(Numeric(14, 6), nullable=True)
    output_rate_usd_per_million: Mapped[Decimal | None] = mapped_column(Numeric(14, 6), nullable=True)
    estimated_cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(16, 8), nullable=True)
    message_id: Mapped[str | None] = mapped_column(ForeignKey("research_messages.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ResearchEvidence(Base):
    """Citation-first metadata/abstract records retrieved or attached by the owner."""

    __tablename__ = "research_evidence"
    __table_args__ = (
        UniqueConstraint("session_id", "source", "source_identifier", name="uq_research_evidence_source"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    session_id: Mapped[str] = mapped_column(ForeignKey("research_sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    source: Mapped[str] = mapped_column(String(40), nullable=False)
    source_identifier: Mapped[str] = mapped_column(String(255), nullable=False)
    title: Mapped[str] = mapped_column(String(1000), nullable=False)
    url: Mapped[str] = mapped_column(String(2048), nullable=False)
    year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    snippet: Mapped[str] = mapped_column(Text, default="", nullable=False)
    metadata_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class ResearchHypothesis(Base):
    """User-reviewed research hypothesis linked to evidence in one session."""

    __tablename__ = "research_hypotheses"
    __table_args__ = (
        CheckConstraint("review_status IN ('unreviewed', 'accepted_for_followup', 'declined')", name="ck_research_hypothesis_status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    session_id: Mapped[str] = mapped_column(ForeignKey("research_sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    statement: Mapped[str] = mapped_column(Text, nullable=False)
    rationale: Mapped[str] = mapped_column(Text, default="", nullable=False)
    evidence_ids: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    review_status: Mapped[str] = mapped_column(String(32), default="unreviewed", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class ResearchExperimentPlan(Base):
    """Human-reviewed experiment checklist linked to an assistant response and session evidence."""

    __tablename__ = "research_experiment_plans"
    __table_args__ = (
        CheckConstraint("status IN ('proposed', 'approved', 'declined', 'completed')", name="ck_research_experiment_plan_status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    session_id: Mapped[str] = mapped_column(ForeignKey("research_sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    source_message_id: Mapped[str | None] = mapped_column(ForeignKey("research_messages.id", ondelete="SET NULL"), nullable=True, index=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    objective: Mapped[str] = mapped_column(Text, nullable=False)
    steps_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    evidence_ids: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="proposed", nullable=False)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reviewed_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class ResearchReport(Base):
    """Immutable user-owned Markdown report revisions with explicit review state."""

    __tablename__ = "research_reports"
    __table_args__ = (
        UniqueConstraint("session_id", "report_key", "revision", name="uq_research_report_revision"),
        CheckConstraint("status IN ('draft', 'approved', 'superseded')", name="ck_research_report_status"),
        CheckConstraint("revision >= 1", name="ck_research_report_revision_positive"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    session_id: Mapped[str] = mapped_column(ForeignKey("research_sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    report_key: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    content_markdown: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="draft", nullable=False)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    approved_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class ResearchSearch(Base):
    """User-visible, owner-scoped literature query history."""

    __tablename__ = "research_searches"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    session_id: Mapped[str] = mapped_column(ForeignKey("research_sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    source: Mapped[str] = mapped_column(String(40), nullable=False)
    query: Mapped[str] = mapped_column(String(300), nullable=False)
    result_count: Mapped[int] = mapped_column(Integer, nullable=False)
    result_identifiers: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class ResearchUsageQuota(Base):
    """Atomic per-user monthly request counter to cap concurrent provider spend."""

    __tablename__ = "research_usage_quotas"
    __table_args__ = (UniqueConstraint("user_id", "period_start", name="uq_research_usage_user_period"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    period_start: Mapped[date] = mapped_column(Date(), nullable=False)
    request_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class ValidationBenchmarkRecord(Base):
    """Owner-scoped immutable metadata snapshot for a genuine completed job."""

    __tablename__ = "validation_benchmark_records"
    __table_args__ = (
        UniqueConstraint("job_id", name="uq_validation_benchmark_job"),
        CheckConstraint(
            "category IN ('redocking', 'reproducibility', 'screening', 'other')",
            name="ck_validation_benchmark_category",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    job_id: Mapped[str] = mapped_column(ForeignKey("docking_jobs.id", ondelete="RESTRICT"), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str] = mapped_column(String(24), nullable=False)
    dataset_identifier: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    native_ligand_identifier: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    provenance_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class Organization(Base):
    """Organization workspace container; existing resources remain individually owned."""

    __tablename__ = "organizations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    created_by_user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class OrganizationMembership(Base):
    """Explicit user membership with server-enforced role checks."""

    __tablename__ = "organization_memberships"
    __table_args__ = (
        UniqueConstraint("organization_id", "user_id", name="uq_org_membership_org_user"),
        CheckConstraint(
            "role IN ('owner', 'admin', 'researcher', 'viewer')",
            name="ck_org_membership_role",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    organization_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class OrganizationAuditEvent(Base):
    """Append-only membership and organization audit event."""

    __tablename__ = "organization_audit_events"
    __table_args__ = (
        CheckConstraint(
            "action IN ('organization_created', 'member_added', 'member_role_changed', 'member_removed')",
            name="ck_org_audit_action",
        ),
        CheckConstraint(
            "role_before IS NULL OR role_before IN ('owner', 'admin', 'researcher', 'viewer')",
            name="ck_org_audit_role_before",
        ),
        CheckConstraint(
            "role_after IS NULL OR role_after IN ('owner', 'admin', 'researcher', 'viewer')",
            name="ck_org_audit_role_after",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    organization_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    actor_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    target_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    role_before: Mapped[str | None] = mapped_column(String(16), nullable=True)
    role_after: Mapped[str | None] = mapped_column(String(16), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class BenchmarkRun(Base):
    """Owner-scoped persistent execution record for a curated docking benchmark."""

    __tablename__ = "benchmark_runs"
    __table_args__ = (
        CheckConstraint("status IN ('queued', 'running', 'completed', 'failed', 'canceled')", name="ck_benchmark_run_status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="queued", index=True)
    engine: Mapped[str] = mapped_column(String(40), nullable=False, default="AutoDock Vina")
    engine_version: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    parameters_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    manifest_json: Mapped[list] = mapped_column(JSON, nullable=False)
    aggregate_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    cancellation_requested: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class BenchmarkTargetResult(Base):
    """One target/seed result; failed and excluded cases remain in denominators."""

    __tablename__ = "benchmark_target_results"
    __table_args__ = (
        UniqueConstraint("run_id", "target_id", "seed", name="uq_benchmark_run_target_seed"),
        CheckConstraint("status IN ('queued', 'running', 'completed', 'failed', 'excluded', 'canceled')", name="ck_benchmark_target_status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("benchmark_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    target_id: Mapped[str] = mapped_column(String(160), nullable=False)
    seed: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="queued", index=True)
    receptor_path: Mapped[str] = mapped_column(Text, nullable=False)
    ligand_path: Mapped[str] = mapped_column(Text, nullable=False)
    reference_path: Mapped[str] = mapped_column(Text, nullable=False)
    input_hashes_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    job_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    score: Mapped[float | None] = mapped_column(Numeric(12, 6), nullable=True)
    rmsd_angstrom: Mapped[float | None] = mapped_column(Numeric(12, 6), nullable=True)
    success_2a: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    runtime_seconds: Mapped[float | None] = mapped_column(Numeric(12, 3), nullable=True)
    exclusion_reason: Mapped[str] = mapped_column(Text, default="", nullable=False)
    failure_reason: Mapped[str] = mapped_column(Text, default="", nullable=False)
    execution_key: Mapped[str] = mapped_column(String(64), default="", nullable=False)
