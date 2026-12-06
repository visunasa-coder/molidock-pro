from datetime import datetime
from decimal import Decimal
import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator


class ResearchSessionCreate(BaseModel):
    title: str = Field(default="Research conversation", min_length=1, max_length=200)

    @field_validator("title")
    @classmethod
    def nonblank_title(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Research session title cannot be blank.")
        return value.strip()


class ResearchSessionOut(BaseModel):
    id: str
    title: str
    external_data_consent: bool
    external_consent_provider: str
    external_consent_at: datetime | None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class ResearchConsentUpdate(BaseModel):
    allow_external_data: bool


class ResearchMessageCreate(BaseModel):
    question: str = Field(min_length=1, max_length=8000)

    @field_validator("question")
    @classmethod
    def nonblank_question(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Research question cannot be blank.")
        return value.strip()


class ResearchMessageOut(BaseModel):
    id: str
    role: str
    content: str
    provider: str
    model: str
    prompt_version: str
    input_tokens: int | None
    output_tokens: int | None
    evidence_ids: list[str]
    feedback_rating: str | None = None
    feedback_comment: str | None = None
    feedback_updated_at: datetime | None = None
    created_at: datetime

    model_config = {"from_attributes": True}


class ResearchMessageFeedback(BaseModel):
    rating: Literal["helpful", "unhelpful", "unclear"]
    comment: str = Field(default="", max_length=1000)

    @field_validator("comment")
    @classmethod
    def trim_feedback_comment(cls, value: str) -> str:
        return value.strip()


class ResearchAIRequestOut(BaseModel):
    id: str
    session_id: str
    provider: str
    model: str
    prompt_version: str
    status: str
    error_code: str
    input_tokens: int | None
    output_tokens: int | None
    input_rate_usd_per_million: Decimal | None
    output_rate_usd_per_million: Decimal | None
    estimated_cost_usd: Decimal | None
    message_id: str | None
    created_at: datetime
    finished_at: datetime | None

    model_config = {"from_attributes": True}


class ResearchEvidenceOut(BaseModel):
    id: str
    source: str
    source_identifier: str
    title: str
    url: str
    year: int | None
    snippet: str
    retrieved_at: datetime

    model_config = {"from_attributes": True}


class ResearchEvidenceVersionOut(BaseModel):
    retrieved_at: datetime
    title: str
    url: str
    year: int | None
    snippet: str
    citation_metadata: dict[str, str | list[str]] = Field(default_factory=dict)
    content_sha256: str


class LiteratureSearchRequest(BaseModel):
    query: str = Field(min_length=2, max_length=300)
    limit: int = Field(default=10, ge=1, le=20)
    year_from: int | None = Field(default=None, ge=1800, le=2100, strict=True)
    year_to: int | None = Field(default=None, ge=1800, le=2100, strict=True)
    organism: str | None = Field(default=None, max_length=120)
    disease: str | None = Field(default=None, max_length=120)
    compound: str | None = Field(default=None, max_length=120)
    target: str | None = Field(default=None, max_length=120)

    @field_validator("query")
    @classmethod
    def nonblank_query(cls, value: str) -> str:
        value = value.strip()
        if len(value) < 2:
            raise ValueError("Literature query must contain at least two non-space characters.")
        return value

    @field_validator("organism", "disease", "compound", "target")
    @classmethod
    def validate_filter_term(cls, value: str | None, info) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value or not re.fullmatch(r"[\w][\w .,'()-]{0,119}", value, re.UNICODE):
            raise ValueError(f"{info.field_name.title()} filter must be a plain name of at most 120 characters.")
        return value

    @model_validator(mode="after")
    def valid_publication_year_range(self):
        if (self.year_from is None) != (self.year_to is None):
            raise ValueError("Provide both publication years or leave both blank.")
        if self.year_from is not None:
            if self.year_from > self.year_to:
                raise ValueError("Publication start year must not exceed end year.")
        try:
            from app.services.literature import build_pubmed_query
            build_pubmed_query(
                self.query, year_from=self.year_from, year_to=self.year_to, organism=self.organism,
                disease=self.disease, compound=self.compound, target=self.target,
            )
        except ValueError as exc:
            raise ValueError(str(exc)) from None
        return self


class DOIResolveRequest(BaseModel):
    doi: str = Field(min_length=3, max_length=300)

    @field_validator("doi")
    @classmethod
    def nonblank_doi(cls, value: str) -> str:
        value = value.strip()
        if len(value) < 3:
            raise ValueError("DOI cannot be blank.")
        return value


class ResearchHypothesisCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    statement: str = Field(min_length=1, max_length=8000)
    rationale: str = Field(default="", max_length=8000)
    evidence_ids: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("title", "statement", "rationale")
    @classmethod
    def trim_text(cls, value: str) -> str:
        return value.strip()

    @field_validator("title", "statement")
    @classmethod
    def require_nonblank_text(cls, value: str) -> str:
        if not value:
            raise ValueError("This field cannot be blank.")
        return value

    @field_validator("evidence_ids")
    @classmethod
    def unique_evidence_ids(cls, value: list[str]) -> list[str]:
        if len(value) != len(set(value)) or any(not item or len(item) > 36 for item in value):
            raise ValueError("Evidence identifiers must be unique valid IDs.")
        return value


class ResearchHypothesisDecision(BaseModel):
    review_status: Literal["accepted_for_followup", "declined"]


class ResearchHypothesisOut(BaseModel):
    id: str
    session_id: str
    title: str
    statement: str
    rationale: str
    evidence_ids: list[str]
    review_status: str
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class ResearchExperimentPlanCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    objective: str = Field(min_length=1, max_length=3000)
    steps: list[str] = Field(min_length=1, max_length=12)
    evidence_ids: list[str] = Field(default_factory=list, max_length=20)
    source_message_id: str | None = Field(default=None, max_length=36)

    @field_validator("title", "objective")
    @classmethod
    def trim_plan_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("This field cannot be blank.")
        return value

    @field_validator("steps")
    @classmethod
    def validate_plan_steps(cls, value: list[str]) -> list[str]:
        cleaned = [step.strip() for step in value]
        if any(not step or len(step) > 1000 for step in cleaned):
            raise ValueError("Each plan step must contain 1–1000 non-space characters.")
        if len({step.casefold() for step in cleaned}) != len(cleaned):
            raise ValueError("Plan steps must be unique.")
        return cleaned

    @field_validator("evidence_ids")
    @classmethod
    def unique_plan_evidence_ids(cls, value: list[str]) -> list[str]:
        if len(value) != len(set(value)) or any(not item or len(item) > 36 for item in value):
            raise ValueError("Evidence identifiers must be unique valid IDs.")
        return value

    @field_validator("source_message_id")
    @classmethod
    def valid_source_message_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not re.fullmatch(r"[0-9a-fA-F-]{36}", value):
            raise ValueError("Source message identifier is invalid.")
        return value


class ResearchExperimentPlanDecision(BaseModel):
    status: Literal["approved", "declined", "completed"]


class ResearchExperimentPlanOut(BaseModel):
    id: str
    session_id: str
    source_message_id: str | None
    title: str
    objective: str
    steps_json: list[str]
    evidence_ids: list[str]
    status: str
    reviewed_at: datetime | None
    reviewed_by_user_id: int | None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class ResearchReportCreate(BaseModel):
    title: str = Field(default="Research report", min_length=1, max_length=200)
    content_markdown: str | None = Field(default=None, max_length=30000)

    @field_validator("title")
    @classmethod
    def nonblank_report_title(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Report title cannot be blank.")
        return value.strip()

    @field_validator("content_markdown")
    @classmethod
    def validate_markdown(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("Report content cannot be blank.")
        if re.search(r"</?[A-Za-z][^>]*>", value):
            raise ValueError("Raw HTML is not allowed in research reports.")
        if re.search(r"(?i)(?:javascript|vbscript|data)\s*:", value):
            raise ValueError("Active-content links are not allowed in research reports.")
        if re.search(r"!\[[^\]]*\]\(", value):
            raise ValueError("Remote images are not allowed in research reports.")
        return value


class ResearchReportRevisionCreate(ResearchReportCreate):
    content_markdown: str = Field(min_length=1, max_length=30000)


class ResearchReportApproval(BaseModel):
    approved: bool


class ResearchReportOut(BaseModel):
    id: str
    session_id: str
    report_key: str
    revision: int
    title: str
    content_markdown: str
    status: str
    approved_at: datetime | None
    approved_by_user_id: int | None
    created_at: datetime

    model_config = {"from_attributes": True}
