from collections.abc import AsyncIterator
import asyncio
from contextlib import asynccontextmanager
import logging
import time

from fastapi import FastAPI, Response
from fastapi.middleware.cors import CORSMiddleware

from app.config import get_settings
from app.services.docking import execute_docking_job, recover_docking_jobs_once
from app.services.screening_campaigns import advance_screening_campaigns_once
from app.services.data_lifecycle import cleanup_expired_scientific_data_once
from app.services.scientific_job_queue import claim_next_scientific_job, execute_scientific_job, recover_scientific_jobs_once, request_shutdown_cancellation
from app.middleware import RequestBodyLimitMiddleware
from app.routers import admet, auth, auto, billing, chemistry, docking, health, protein, pubchem, vaccine, toxicity, rdplmi, research, pockets, molecular_design, engines, blind_docking, validation, trajectory, organizations, benchmark_runner, phytochemicals, data_gateway, qsar, scientific_jobs, discovery_candidates, candidate_analysis
settings = get_settings()
logger = logging.getLogger(__name__)


def startup() -> bool:
    settings.storage_dir.mkdir(parents=True, exist_ok=True)
    details = health._readiness_details(Response())
    if details["status"] != "ready":
        logger.error(
            "Background scientific workers are disabled because startup readiness failed: %s",
            details["checks"],
        )
        return False
    return True


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    if not startup():
        # Keep liveness/readiness endpoints available for diagnosis, but do not
        # run recovery sweeps against an incompatible or unmigrated database.
        yield
        return
    stopping = asyncio.Event()
    active_jobs: set[str] = set()
    scientific_job_tasks: set[asyncio.Task] = set()
    slots = asyncio.Semaphore(1)
    last_scientific_data_cleanup = 0.0

    async def run_job(job_id: str) -> None:
        try:
            async with slots:
                await asyncio.to_thread(execute_docking_job, job_id)
        finally:
            active_jobs.discard(job_id)

    async def run_scientific_job(job_id: str) -> None:
        try:
            await asyncio.to_thread(execute_scientific_job, job_id)
        finally:
            active_jobs.discard(job_id)

    async def monitor_jobs() -> None:
        nonlocal last_scientific_data_cleanup
        while not stopping.is_set():
            try:
                queued = await asyncio.to_thread(recover_docking_jobs_once)
                for job_id in queued:
                    if job_id not in active_jobs:
                        active_jobs.add(job_id)
                        asyncio.create_task(run_job(job_id))
                await asyncio.to_thread(recover_scientific_jobs_once)
                if not active_jobs:
                    scientific_job_id = await asyncio.to_thread(claim_next_scientific_job)
                    if scientific_job_id is not None:
                        active_jobs.add(scientific_job_id)
                        task = asyncio.create_task(run_scientific_job(scientific_job_id))
                        scientific_job_tasks.add(task)
                        task.add_done_callback(scientific_job_tasks.discard)
                await asyncio.to_thread(advance_screening_campaigns_once)
            except Exception:
                logger.exception("Local docking job recovery sweep failed")
            if time.monotonic() - last_scientific_data_cleanup >= 3600:
                try:
                    await asyncio.to_thread(cleanup_expired_scientific_data_once)
                    last_scientific_data_cleanup = time.monotonic()
                except Exception:
                    logger.exception("Expired temporary scientific-data cleanup failed")
            try:
                await asyncio.wait_for(stopping.wait(), timeout=15)
            except TimeoutError:
                pass

    monitor = asyncio.create_task(monitor_jobs())
    try:
        yield
    finally:
        stopping.set()
        await asyncio.to_thread(request_shutdown_cancellation)
        if scientific_job_tasks:
            await asyncio.gather(*scientific_job_tasks, return_exceptions=True)
        await monitor


app = FastAPI(title=settings.app_name, version="1.0.0", lifespan=lifespan)

app.add_middleware(
    RequestBodyLimitMiddleware,
    max_bytes=settings.upload_limit_bytes + 1024 * 1024,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(health.router)
app.include_router(auth.router)
app.include_router(docking.router)
app.include_router(admet.router)
app.include_router(chemistry.router)
app.include_router(billing.router)
app.include_router(pubchem.router)
app.include_router(protein.router)
app.include_router(auto.router)
app.include_router(vaccine.router)
app.include_router(toxicity.router)
app.include_router(research.router)
def include_release_rdplmi_routers(application: FastAPI, *, enabled: bool) -> None:
    """Expose RDPLMI endpoints only when the release feature is enabled."""
    if enabled:
        application.include_router(rdplmi.router)
        application.include_router(research.rdplmi_compat_router)


include_release_rdplmi_routers(app, enabled=settings.release_rdplmi_enabled)
app.include_router(pockets.router)
app.include_router(molecular_design.router)
app.include_router(engines.router)
app.include_router(blind_docking.router)
app.include_router(validation.router)

app.include_router(trajectory.router)
app.include_router(organizations.router)
app.include_router(benchmark_runner.router)
app.include_router(phytochemicals.router)
from app.routers import screening
app.include_router(screening.router)
app.include_router(data_gateway.router)
app.include_router(qsar.router)
app.include_router(scientific_jobs.router)
app.include_router(discovery_candidates.router)
app.include_router(candidate_analysis.router)
