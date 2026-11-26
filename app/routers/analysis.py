from fastapi import APIRouter, Depends, Query

from app.controllers.analysis_controller import AnalysisController, get_controller
from app.schemas.models import AnalysisRequest, JobStatus

router = APIRouter(prefix="/api/v1", tags=["analysis"])


@router.post("/analysis", response_model=JobStatus, status_code=202,
             summary="Start analysis job (scrape + interaction graph)")
async def start_analysis(
    body: AnalysisRequest,
    wait: bool = Query(False, description="Block until finished and return result inline"),
    ctl: AnalysisController = Depends(get_controller),
):
    return await ctl.start(body, wait)


@router.post("/plan", summary="Estimate API calls + credits for a request (spends nothing)")
async def plan_analysis(body: AnalysisRequest, ctl: AnalysisController = Depends(get_controller)):
    return await ctl.plan(body)


@router.get("/analysis/{job_id}", response_model=JobStatus, summary="Poll job status / result")
async def get_analysis(job_id: str, ctl: AnalysisController = Depends(get_controller)):
    return ctl.get(job_id)


@router.get("/cache", summary="List cached users (MongoDB)")
async def list_cache(ctl: AnalysisController = Depends(get_controller)):
    return await ctl.cache_list()


@router.delete("/cache/{username}", summary="Delete one user's cache")
async def delete_cache(username: str, ctl: AnalysisController = Depends(get_controller)):
    return await ctl.cache_delete(username)


@router.get("/usage", summary="Requests + estimated credits used today (UTC)")
async def usage(ctl: AnalysisController = Depends(get_controller)):
    return await ctl.usage_today()
