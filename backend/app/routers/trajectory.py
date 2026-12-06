from pathlib import Path
import re

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from fastapi.responses import FileResponse

from app.config import get_settings
from app.deps import get_current_user
from app.models import User
from app.services.files import assert_inside_storage, persist_upload
from app.services.trajectory_analysis import (
    MAX_TRAJECTORY_BYTES,
    TrajectoryAnalysisError,
    analyze_multimodel_pdb,
)


router = APIRouter(prefix="/trajectory", tags=["Molecular trajectory analysis"])
TRAJECTORY_FILENAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,100}\.pdb$")


@router.post("/analyze")
async def analyze_trajectory(
    trajectory_file: UploadFile = File(...),
    user: User = Depends(get_current_user),
) -> dict:
    """Analyze an uploaded multi-model PDB; this endpoint does not run MD."""
    settings = get_settings()
    destination = settings.storage_dir / "uploads" / f"user_{user.id}" / "trajectories"
    stored = await persist_upload(
        trajectory_file,
        destination,
        {".pdb"},
        max_bytes=MAX_TRAJECTORY_BYTES,
    )
    try:
        result = analyze_multimodel_pdb(stored.path)
    except TrajectoryAnalysisError as exc:
        stored.path.unlink(missing_ok=True)
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    except RuntimeError as exc:
        stored.path.unlink(missing_ok=True)
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    result.update({
        "trajectory_id": stored.path.name,
        "input_sha256": stored.sha256,
        "input_size_bytes": stored.size_bytes,
        "download_path": f"/trajectory/files/{stored.path.name}",
        "execution_status": "analysis_completed",
    })
    return result


@router.get("/files/{filename}")
def download_trajectory(filename: str, user: User = Depends(get_current_user)) -> FileResponse:
    if not TRAJECTORY_FILENAME_RE.fullmatch(filename):
        raise HTTPException(status_code=404, detail="Trajectory file not found")
    settings = get_settings()
    path = assert_inside_storage(settings.storage_dir / "uploads" / f"user_{user.id}" / "trajectories" / filename)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Trajectory file not found")
    return FileResponse(path, filename=filename, media_type="chemical/x-pdb")
