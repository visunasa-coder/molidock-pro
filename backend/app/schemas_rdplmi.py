from datetime import datetime
from typing import Literal
import re

from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field, field_validator


EvidenceType = Literal[
    "traditional_knowledge_documentation",
    "ethnobotanical_observation",
    "in_vitro",
    "in_vivo",
    "computational",
    "clinical",
    "review",
    "other",
]


class RDPLMIResearchRecord(BaseModel):
    """Provenance-first intake contract; this model does not assert efficacy."""

    knowledge_system: Literal[
        "IKS", "other_traditional_knowledge", "published_literature"
    ] = "IKS"

    rare_disease_name: str = Field(min_length=2, max_length=200)
    disease_identifier: str = Field(default="", max_length=80)

    botanical_name: str = Field(default="", max_length=200)
    plant_part: str = Field(default="", max_length=120)
    traditional_preparation: str = Field(default="", max_length=500)
    knowledge_context: str = Field(default="", max_length=2000)

    compound_name: str = Field(default="", max_length=200)
    pubchem_cid: int | None = Field(default=None, gt=0)
    smiles: str = Field(default="", max_length=4000)

    target_gene_symbol: str = Field(default="", max_length=40)
    target_uniprot_id: str = Field(default="", max_length=20)
    structure_pdb_id: str = Field(default="", max_length=4)

    evidence_type: EvidenceType
    source_title: str = Field(min_length=3, max_length=300)
    source_url: AnyHttpUrl
    source_accession_or_doi: str = Field(default="", max_length=200)
    evidence_summary: str = Field(min_length=5, max_length=3000)
    limitations: str = Field(min_length=5, max_length=2000)

    @field_validator("structure_pdb_id")
    @classmethod
    def validate_pdb_id(cls, value: str) -> str:
        value = value.strip().upper()
        if value and not re.fullmatch(r"[0-9][A-Z0-9]{3}", value):
            raise ValueError("structure_pdb_id must be a valid four-character PDB ID.")
        return value

    @field_validator("target_uniprot_id")
    @classmethod
    def normalize_uniprot_id(cls, value: str) -> str:
        return value.strip().upper()

    @field_validator("target_gene_symbol", "botanical_name", "compound_name")
    @classmethod
    def trim_identifiers(cls, value: str) -> str:
        return value.strip()


class RDPLMIRecordOut(RDPLMIResearchRecord):
    """Persisted record returned to its authenticated owner."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: int
    created_at: datetime


RDPLMIInputType = Literal[
    "rare_disease", "disease", "gene_symbol", "protein_name", "uniprot_accession",
    "pdb_id", "compound_name", "smiles", "botanical_name", "unknown",
]


class RDPLMIProjectCreate(BaseModel):
    title: str = Field(min_length=2, max_length=200)
    objective: str = Field(default="", max_length=4000)
    input_type: RDPLMIInputType
    input_value: str = Field(min_length=1, max_length=4000)

    @field_validator("title", "input_value")
    @classmethod
    def trim_required_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Value cannot be blank.")
        return value


class RDPLMIProjectUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=2, max_length=200)
    objective: str | None = Field(default=None, max_length=4000)

    @field_validator("title")
    @classmethod
    def trim_title(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("Project title cannot be blank.")
        return value.strip() if value is not None else None


class RDPLMIWorkflowModeUpdate(BaseModel):
    mode: Literal["manual", "guided", "automated"]
    approved_operations: list[str] = Field(default_factory=list, max_length=30)
    max_jobs: int = Field(default=1, ge=1, le=3)
    max_runtime_minutes: int = Field(default=30, ge=1, le=240)


class RDPLMIStageReview(BaseModel):
    decision: Literal["approve", "skip", "reject"]
    rationale: str = Field(min_length=8, max_length=1000)


class RDPLMIWorkflowDiscoveryOutput(BaseModel):
    discovery_run_id: str = Field(min_length=1, max_length=36)


class RDPLMIWorkflowResultOutput(BaseModel):
    result_type: Literal["screening_campaign", "docking_job", "scientific_execution_job", "candidate_analysis_run"]
    result_id: str = Field(min_length=1, max_length=36)


class RDPLMIConsentUpdate(BaseModel):
    consented: bool


class RDPLMILiteratureSearch(BaseModel):
    query: str = Field(min_length=2, max_length=300)
    limit: int = Field(default=10, ge=1, le=20)

    @field_validator("query")
    @classmethod
    def trim_query(cls, value: str) -> str:
        value = value.strip()
        if len(value) < 2:
            raise ValueError("Literature query must contain at least two non-space characters.")
        return value


class RDPLMIProjectOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: int
    title: str
    objective: str
    input_type: str
    input_value: str
    status: str
    resolved_disease_identifier: str
    resolved_disease_profile: dict
    investigation_state: dict
    external_data_consent: bool
    external_data_consent_at: datetime | None
    created_at: datetime
    updated_at: datetime


class RDPLMIDiscoveryRunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    provider: str
    capability: str
    query: str
    status: str
    result_count: int
    results: list[dict]
    provenance: dict
    retrieved_at: datetime


class RDPLMISelectDisease(BaseModel):
    identifier: str = Field(min_length=4, max_length=100)

    @field_validator("identifier")
    @classmethod
    def trim_identifier(cls, value: str) -> str:
        return value.strip().upper()


class RDPLMISelectCompound(BaseModel):
    pubchem_cid: int = Field(gt=0)


class RDPLMISelectSmilesIdentity(BaseModel):
    canonical_isomeric_smiles: str = Field(min_length=1, max_length=4000)

    @field_validator("canonical_isomeric_smiles")
    @classmethod
    def trim_smiles_identity(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("A canonical isomeric SMILES identity is required.")
        return value


class RDPLMITargetReview(BaseModel):
    run_id: str = Field(min_length=36, max_length=36)
    target_id: str = Field(min_length=1, max_length=120)
    classification: Literal["causal", "associated", "biomarker", "downstream", "established_therapeutic", "hypothetical"]
    intervention_direction: Literal["increase", "decrease", "modulate", "unknown"] = "unknown"
    rationale: str = Field(min_length=10, max_length=1500)
    approved_for_structure_review: bool = False

    @field_validator("target_id", "rationale")
    @classmethod
    def trim_review_fields(cls, value: str) -> str:
        return value.strip()


class RDPLMIShortlistCoconut(BaseModel):
    catalog_record_id: str = Field(min_length=1, max_length=200)

    @field_validator("catalog_record_id")
    @classmethod
    def trim_catalog_id(cls, value: str) -> str:
        return value.strip()


class RDPLMIShortlistLibraryCompound(BaseModel):
    compound_record_id: str = Field(min_length=1, max_length=36)

    @field_validator("compound_record_id")
    @classmethod
    def trim_compound_id(cls, value: str) -> str:
        return value.strip()


class RDPLMIShortlistRemove(BaseModel):
    candidate_id: str = Field(min_length=1, max_length=240)

    @field_validator("candidate_id")
    @classmethod
    def trim_candidate_id(cls, value: str) -> str:
        return value.strip()


class RDPLMIShortlistReview(BaseModel):
    review_status: Literal["prioritize_for_followup", "hold", "rejected"]
    rationale: str = Field(min_length=10, max_length=1500)

    @field_validator("rationale")
    @classmethod
    def trim_review_rationale(cls, value: str) -> str:
        value = value.strip()
        if len(value) < 10:
            raise ValueError("Provide at least 10 characters of review rationale.")
        return value


class RDPLMIShortlistTargetAssignment(BaseModel):
    candidate_id: str = Field(min_length=1, max_length=240)
    target_id: str = Field(default="", max_length=120)

    @field_validator("candidate_id", "target_id")
    @classmethod
    def trim_assignment_fields(cls, value: str) -> str:
        return value.strip()


class RDPLMIShortlistEvidenceLink(BaseModel):
    candidate_id: str = Field(min_length=1, max_length=240)
    record_id: str = Field(min_length=36, max_length=36)
    relation_type: Literal["disease_compound_association", "compound_target_activity", "botanical_occurrence", "other"]
    target_id: str = Field(default="", max_length=120)
    researcher_interpretation: str = Field(min_length=10, max_length=1500)

    @field_validator("candidate_id", "record_id", "target_id", "researcher_interpretation")
    @classmethod
    def trim_evidence_link_fields(cls, value: str) -> str:
        return value.strip()

    @field_validator("researcher_interpretation")
    @classmethod
    def validate_evidence_link_interpretation(cls, value: str) -> str:
        if len(value) < 10:
            raise ValueError("Provide at least 10 characters describing the researcher's evidence interpretation.")
        return value


class RDPLMISelectStructureCandidate(BaseModel):
    run_id: str = Field(min_length=36, max_length=36)
    target_id: str = Field(min_length=1, max_length=120)
    pdb_id: str = Field(min_length=4, max_length=8)

    @field_validator("target_id")
    @classmethod
    def trim_structure_target_id(cls, value: str) -> str:
        return value.strip()

    @field_validator("pdb_id")
    @classmethod
    def validate_pdb_entry_id(cls, value: str) -> str:
        value = value.strip().upper()
        if not re.fullmatch(r"[0-9][A-Z0-9]{3}", value):
            raise ValueError("A valid four-character PDB entry identifier is required.")
        return value
