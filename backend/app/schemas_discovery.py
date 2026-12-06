from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


CandidateStage = Literal["hit", "lead", "optimization"]
CandidateDecision = Literal["pending", "accepted", "hold", "rejected"]


class CandidateReviewCreate(BaseModel):
    stage: CandidateStage
    compound_id: str | None = Field(default=None, min_length=36, max_length=36)
    structure_name: str = Field(default="", max_length=200)
    structure_format: Literal["", "smiles", "sdf", "mol", "pdbqt"] = ""
    structure_input: str = Field(default="", max_length=250_000)
    screening_campaign_id: str | None = Field(default=None, min_length=36, max_length=36)
    screening_item_id: str | None = Field(default=None, min_length=36, max_length=36)
    parent_candidate_id: str | None = Field(default=None, min_length=36, max_length=36)
    rdplmi_project_id: str | None = Field(default=None, min_length=36, max_length=36)
    rdplmi_candidate_id: str | None = Field(default=None, max_length=240)
    evidence_class: Literal["computational_screening", "experimental_assay_claim", "literature_claim", "researcher_assessment"]
    evidence_reference: str = Field(default="", max_length=1000)
    evidence_summary: str = Field(min_length=15, max_length=4000)
    criteria: dict[str, str | float | int | bool | None] = Field(default_factory=dict, max_length=20)
    rationale: str = Field(min_length=10, max_length=4000)

    @field_validator("structure_format", mode="before")
    @classmethod
    def normalize_structure_format(cls, value):
        return value.strip().lower() if isinstance(value, str) else value

    @field_validator("structure_input")
    @classmethod
    def require_matching_structure_fields(cls, value, info):
        fmt = info.data.get("structure_format", "")
        if value.strip() and not fmt:
            raise ValueError("Select the structure format when supplying a direct structure.")
        if fmt and not value.strip():
            raise ValueError("A structure input is required for the selected format.")
        if value.strip() and info.data.get("compound_id"):
            raise ValueError("Choose either a saved compound or a direct structure input, not both.")
        if value.strip() and not info.data.get("structure_name", "").strip():
            raise ValueError("Give the directly supplied structure a researcher-provided label.")
        if not value.strip() and not info.data.get("compound_id"):
            raise ValueError("Choose an owned compound or provide a direct molecular structure.")
        return value

    @field_validator("criteria")
    @classmethod
    def criteria_are_bounded_and_finite(cls, value):
        import math
        for key, entry in value.items():
            if not key.strip() or len(key) > 80:
                raise ValueError("Criteria names must be nonempty and at most 80 characters.")
            if isinstance(entry, float) and not math.isfinite(entry):
                raise ValueError("Numeric criteria must be finite.")
            if isinstance(entry, str) and len(entry) > 500:
                raise ValueError("Text criteria values are limited to 500 characters.")
        return value


class CandidateReviewDecision(BaseModel):
    decision: CandidateDecision
    rationale: str = Field(min_length=10, max_length=4000)


class CandidateReviewSummaryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    stage: str
    compound_id: str | None
    structure_name: str
    structure_format: str
    structure_validation_status: str
    campaign_id: str | None
    campaign_item_id: str | None
    rdplmi_project_id: str | None
    rdplmi_candidate_id: str | None
    parent_candidate_id: str | None
    decision: str
    evidence_class: str
    evidence_reference: str
    evidence_summary: str
    criteria_json: dict
    rationale: str
    provenance_json: dict
    created_at: datetime
    updated_at: datetime


class CandidateReviewOut(CandidateReviewSummaryOut):
    structure_input: str
