"""Owner-scoped assay analysis for Hit, Lead, and Optimization workspaces."""
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import get_current_user
from app.models import CandidateAnalysisRun, User
from app.services.candidate_analysis import analyze_assay_rows, compare_optimization_analogs, select_assay_candidates, select_lead_candidates

router = APIRouter(prefix="/discovery/analysis", tags=["candidate scientific analysis"])


class AssayMeasurement(BaseModel):
    measurement_id: str = Field(min_length=1, max_length=160)
    candidate_id: str = Field(min_length=1, max_length=160)
    endpoint: str = Field(min_length=1, max_length=80)
    value: float
    unit: str = Field(min_length=1, max_length=40)
    assay_context: str = Field(min_length=1, max_length=300)
    source_reference: str = Field(min_length=1, max_length=1000)
    evidence_class: str = Field(default="experimental_measurement", max_length=40)
    direction: Literal["max", "min"] | None = None


class AssayAnalysisRequest(BaseModel):
    stage: Literal["hit", "lead", "optimization"]
    title: str = Field(min_length=1, max_length=200)
    measurements: list[AssayMeasurement] = Field(min_length=1, max_length=5000)
    multiobjective_group_ids: list[str] = Field(default_factory=list, max_length=10)
    selection_group_id: str | None = Field(default=None, min_length=1, max_length=40)
    selection_threshold: float | None = None
    minimum_replicates: int = Field(default=1, ge=1, le=100)
    optimization_parent_candidate_id: str | None = Field(default=None, min_length=1, max_length=160)
    optimization_group_ids: list[str] = Field(default_factory=list, max_length=10)
    lead_selection_max_pareto_layer: int | None = Field(default=None, ge=1, le=500)
    lead_selection_minimum_replicates: int = Field(default=1, ge=1, le=100)

    @model_validator(mode="after")
    def validate_hit_selection(self):
        if (self.selection_group_id is None) != (self.selection_threshold is None):
            raise ValueError("selection_group_id and selection_threshold must be supplied together.")
        if self.selection_group_id is not None and self.stage != "hit":
            raise ValueError("Threshold-based hit selection is available only for the hit stage.")
        if bool(self.optimization_parent_candidate_id) != bool(self.optimization_group_ids):
            raise ValueError("optimization_parent_candidate_id and optimization_group_ids must be supplied together.")
        if self.optimization_parent_candidate_id is not None and self.stage != "optimization":
            raise ValueError("Parent-versus-analog comparison is available only for the optimization stage.")
        if self.lead_selection_max_pareto_layer is not None and self.stage != "lead":
            raise ValueError("Pareto lead selection is available only for the lead stage.")
        if self.lead_selection_max_pareto_layer is not None and len(self.multiobjective_group_ids) < 2:
            raise ValueError("Lead selection requires at least two selected assay objectives.")
        return self


def _run_out(run: CandidateAnalysisRun) -> dict:
    return {"id": run.id, "stage": run.stage, "title": run.title, "input": run.input_json,
        "result": run.result_json, "created_at": run.created_at.isoformat()}


@router.post("/assays", status_code=201)
def analyze_assays(payload: AssayAnalysisRequest, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict:
    source_rows = [item.model_dump() for item in payload.measurements]
    try:
        result = analyze_assay_rows(source_rows, multiobjective_group_ids=payload.multiobjective_group_ids)
        if payload.selection_group_id is not None:
            result["hit_selection"] = select_assay_candidates(
                result,
                group_id=payload.selection_group_id,
                threshold=payload.selection_threshold,
                minimum_replicates=payload.minimum_replicates,
            )
        if payload.optimization_parent_candidate_id is not None:
            result["optimization_comparison"] = compare_optimization_analogs(
                result,
                parent_candidate_id=payload.optimization_parent_candidate_id,
                group_ids=payload.optimization_group_ids,
            )
        if payload.lead_selection_max_pareto_layer is not None:
            result["lead_selection"] = select_lead_candidates(
                result,
                maximum_pareto_layer=payload.lead_selection_max_pareto_layer,
                minimum_replicates=payload.lead_selection_minimum_replicates,
            )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    run = CandidateAnalysisRun(user_id=user.id, stage=payload.stage, title=payload.title.strip(),
        input_json={"measurements": source_rows, "multiobjective_group_ids": payload.multiobjective_group_ids,
                    "selection_group_id": payload.selection_group_id, "selection_threshold": payload.selection_threshold,
                    "minimum_replicates": payload.minimum_replicates,
                    "optimization_parent_candidate_id": payload.optimization_parent_candidate_id,
                    "optimization_group_ids": payload.optimization_group_ids,
                    "lead_selection_max_pareto_layer": payload.lead_selection_max_pareto_layer,
                    "lead_selection_minimum_replicates": payload.lead_selection_minimum_replicates}, result_json=result, created_at=datetime.now(timezone.utc))
    db.add(run)
    db.commit()
    db.refresh(run)
    return _run_out(run)


@router.get("/assays")
def list_assay_analyses(stage: Literal["hit", "lead", "optimization"] | None = None,
                        db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> list[dict]:
    query = select(CandidateAnalysisRun).where(CandidateAnalysisRun.user_id == user.id)
    if stage:
        query = query.where(CandidateAnalysisRun.stage == stage)
    return [_run_out(run) for run in db.execute(query.order_by(desc(CandidateAnalysisRun.created_at)).limit(100)).scalars()]


@router.get("/assays/{run_id}")
def get_assay_analysis(run_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict:
    run = db.get(CandidateAnalysisRun, run_id)
    if run is None or run.user_id != user.id:
        raise HTTPException(status_code=404, detail="Analysis run not found")
    return _run_out(run)
