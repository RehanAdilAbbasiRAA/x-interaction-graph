import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.config import get_settings
from app.controllers.analysis_controller import AnalysisController
from app.db import Mongo, Usage, safe_uri
from app.routers import analysis
from app.services.analysis_service import AnalysisService
from app.services.cache_service import CacheService
from app.services.job_service import JobService
from app.services.scraper_service import ScraperService
from app.services.twitterapi_client import TwitterAPIClient
from app.services.x_api_client import XAPIClient
from app.utils.rate_limiter import RateLimiter

FRONTEND_DIST = Path(__file__).resolve().parent.parent / "frontend" / "dist"


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = get_settings()
    logging.basicConfig(
        level=s.LOG_LEVEL, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    log = logging.getLogger("app")
    if not s.TWITTERAPI_IO_API_KEY:
        log.warning("TWITTERAPI_IO_API_KEY missing in .env (cache_only requests still work)")

    mongo = Mongo(s.MONGO_URI, s.MONGO_DB)
    await mongo.init()  # ping + create collections + indexes
    usage = Usage(mongo, s.DAILY_CREDIT_BUDGET)

    limiter = RateLimiter(s.REQUEST_INTERVAL_SECONDS)
    client = TwitterAPIClient(s, limiter, usage)
    x_client = XAPIClient(s)
    cache = CacheService(mongo, s.CACHE_TTL_HOURS)
    scraper = ScraperService(client, cache, s, x_client)
    analysis_service = AnalysisService(scraper, client, s, x_client)
    jobs = JobService(analysis_service)
    app.state.controller = AnalysisController(s, jobs, cache, usage)
    log.info(
        "ready: mongo=%s/%s profiles=%s interval=%.1fs budget=%s",
        safe_uri(s.MONGO_URI), s.MONGO_DB,
        "official X API" if x_client.configured else "twitterapi.io (no X credentials in .env)",
        s.REQUEST_INTERVAL_SECONDS, s.DAILY_CREDIT_BUDGET or "off",
    )
    yield
    await client.aclose()
    await x_client.aclose()
    await mongo.close()


app = FastAPI(
    title="X Interaction Graph",
    description="Scrape X users via twitterapi.io, cache in MongoDB, map who interacts with whom.",
    version="2.0.0",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in get_settings().CORS_ORIGINS.split(",") if o.strip()],
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(analysis.router)


@app.get("/health", tags=["meta"])
async def health():
    return {"status": "ok"}


# `npm run build` in frontend/ -> UI served at http://127.0.0.1:8000/ (same origin, no CORS)
if FRONTEND_DIST.is_dir():
    app.mount("/", StaticFiles(directory=FRONTEND_DIST, html=True), name="ui")
