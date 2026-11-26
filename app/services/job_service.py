import asyncio
import logging
import uuid
from typing import Optional

from app.schemas.models import AnalysisRequest, AnalysisResult, JobStatus
from app.services.analysis_service import AnalysisService
from app.utils.helpers import now_iso

log = logging.getLogger(__name__)
MAX_PROGRESS_LINES = 200


class Job:
    def __init__(self, req: AnalysisRequest):
        self.id = uuid.uuid4().hex[:12]
        self.req = req
        self.status = "queued"
        self.progress: list[str] = []
        self.created_at = now_iso()
        self.started_at: Optional[str] = None
        self.finished_at: Optional[str] = None
        self.error: Optional[str] = None
        self.result: Optional[AnalysisResult] = None
        self.done = asyncio.Event()
        self.task: Optional[asyncio.Task] = None

    def log(self, msg: str) -> None:
        self.progress.append(f"{now_iso()} {msg}")
        del self.progress[:-MAX_PROGRESS_LINES]
        log.info("[job %s] %s", self.id, msg)

    def to_status(self, with_result: bool = True) -> JobStatus:
        return JobStatus(
            job_id=self.id, status=self.status, progress=self.progress[-30:],
            created_at=self.created_at, started_at=self.started_at, finished_at=self.finished_at,
            error=self.error, result=self.result if with_result else None,
        )


class JobService:
    """In-memory jobs. One job at a time (global rate limit is shared anyway).

    Restart loses jobs, NOT data: re-POST same request, cache answers instantly.
    """

    def __init__(self, analysis: AnalysisService):
        self.analysis = analysis
        self.jobs: dict[str, Job] = {}
        self._gate = asyncio.Semaphore(1)

    def submit(self, req: AnalysisRequest) -> Job:
        job = Job(req)
        self.jobs[job.id] = job
        job.task = asyncio.create_task(self._run(job))
        return job

    def get(self, job_id: str) -> Optional[Job]:
        return self.jobs.get(job_id)

    async def _run(self, job: Job) -> None:
        async with self._gate:
            job.status = "running"
            job.started_at = now_iso()
            try:
                job.result = await self.analysis.run(job.req, job.log)
                job.status = "completed"
                job.log("done")
            except Exception as exc:  # noqa: BLE001
                log.exception("job %s failed", job.id)
                job.status = "failed"
                job.error = f"{type(exc).__name__}: {exc}"
            finally:
                job.finished_at = now_iso()
                job.done.set()
