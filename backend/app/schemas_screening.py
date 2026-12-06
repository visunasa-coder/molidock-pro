from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class ScreeningCampaignCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    source_job_id: str = Field(min_length=36, max_length=36)
    compound_ids: list[str] = Field(min_length=2, max_length=100)
    target_id: str = Field(min_length=1, max_length=120)
    mechanism_review: str = Field(min_length=20, max_length=4000)
    therapeutic_direction: str = Field(min_length=10, max_length=1000)
    druggability_review: str = Field(min_length=20, max_length=4000)
    structure_review: str = Field(min_length=20, max_length=4000)
    parameters: dict = Field(default_factory=dict)
    seconds_per_pair_estimate: int = Field(ge=1, le=86400)
    max_wall_seconds: int = Field(ge=60, le=604800)
    max_cpu_hours: float = Field(gt=0, le=1000)
    max_concurrent_jobs: int = Field(default=1, ge=1, le=8)


class ScreeningCampaignApproval(BaseModel):
    approved: bool
    acknowledge_computational_evidence: bool


class ScreeningCampaignOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    status: str
    source_job_id: str
    target_review_json: dict
    compound_ids_json: list
    parameters_json: dict
    resource_estimate_json: dict
    resource_approval_json: dict
    execution_cursor: int
    created_at: datetime
    approved_at: datetime | None
    started_at: datetime | None
    completed_at: datetime | None
    updated_at: datetime
