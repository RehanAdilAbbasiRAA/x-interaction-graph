from fastapi import HTTPException, Request

from app.config import Settings
from app.db import Usage
from app.schemas.models import AnalysisRequest, JobStatus
from app.services.cache_service import CacheService
from app.services.job_service import JobService
from app.utils.helpers import normalize_username


class AnalysisController:
    def __init__(self, settings: Settings, jobs: JobService, cache: CacheService, usage: Usage):
        self.s = settings
        self.jobs = jobs
        self.cache = cache
        self.usage = usage

    def _check(self, req: AnalysisRequest) -> None:
        if len(req.usernames) > self.s.MAX_USERS_PER_REQUEST:
            raise HTTPException(422, f"max {self.s.MAX_USERS_PER_REQUEST} usernames per request")

    async def start(self, req: AnalysisRequest, wait: bool) -> JobStatus:
        self._check(req)
        if not req.cache_only and not self.s.TWITTERAPI_IO_API_KEY:
            raise HTTPException(500, "TWITTERAPI_IO_API_KEY not set in .env")
        job = self.jobs.submit(req)
        if wait:
            await job.done.wait()
        return job.to_status()

    async def plan(self, req: AnalysisRequest) -> dict:
        self._check(req)
        return await self.jobs.analysis.plan(req)

    def get(self, job_id: str) -> JobStatus:
        job = self.jobs.get(job_id)
        if not job:
            raise HTTPException(404, "job not found (server restarted? re-POST: cache is kept)")
        return job.to_status()

    async def cache_list(self) -> list[dict]:
        return await self.cache.list()

    async def cache_delete(self, username: str) -> dict:
        try:
            u = normalize_username(username)
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        return {"username": u, "deleted": await self.cache.delete(u)}

    async def usage_today(self) -> dict:
        return await self.usage.today()


def get_controller(request: Request) -> AnalysisController:
    return request.app.state.controller
