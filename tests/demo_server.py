"""Run the full backend on in-memory MongoDB with FAKE X data (0 credits, no mongod, no keys).
UI check:  python tests/demo_server.py   then open http://127.0.0.1:8000  (needs `npm run build` in frontend/)
"""
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.update(
    TWITTERAPI_IO_API_KEY="demo", X_BEARER_TOKEN="xtoken", MONGO_URI="mongomock://",
    REQUEST_INTERVAL_SECONDS="0", REPLIES_PAGE_SIZE="2", LOG_LEVEL="INFO",
)
import httpx  # noqa: E402
import uvicorn  # noqa: E402

from app.main import app  # noqa: E402
from mock_x import handler, x_handler  # noqa: E402


_orig = app.router.lifespan_context


@asynccontextmanager
async def _lifespan(a):
    async with _orig(a):  # real startup (Mongo init, wiring), then swap HTTP for fakes
        ctl = a.state.controller
        ctl.jobs.analysis.client._http = httpx.AsyncClient(base_url="https://api.twitterapi.io", transport=httpx.MockTransport(handler))
        ctl.jobs.analysis.scraper.x._http = httpx.AsyncClient(base_url="https://api.x.com", transport=httpx.MockTransport(x_handler))
        yield


app.router.lifespan_context = _lifespan


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8000)
