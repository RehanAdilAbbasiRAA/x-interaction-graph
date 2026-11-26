import math
from typing import Callable, Optional

from app.config import Settings
from app.schemas.models import AnalysisRequest, AnalysisResult
from app.services.graph_service import build_analysis
from app.services.scraper_service import ScrapeOptions, ScraperService
from app.services.twitterapi_client import TwitterAPIClient
from app.services.x_api_client import XAPIClient


class AnalysisService:
    """Pipeline: scrape (cache first) each user one after another, then build graph."""

    def __init__(
        self,
        scraper: ScraperService,
        client: TwitterAPIClient,
        settings: Settings,
        x_client: Optional[XAPIClient] = None,
    ):
        self.scraper = scraper
        self.client = client
        self.x = x_client
        self.s = settings

    def resolve(self, req: AnalysisRequest) -> tuple[ScrapeOptions, int, dict]:
        s = self.s
        posts_limit = min(req.posts_limit or s.DEFAULT_POSTS_LIMIT, s.MAX_POSTS_LIMIT)
        top_n = min(req.top_n or s.DEFAULT_TOP_N, s.MAX_TOP_N)
        replies_per_post = min(req.replies_per_post or s.DEFAULT_REPLIES_PER_POST, s.MAX_REPLIES_PER_POST)
        retweeter_pages = min(req.retweeter_pages or s.DEFAULT_RETWEETER_PAGES, s.MAX_RETWEETER_PAGES)
        quotes_per_post = min(req.quotes_per_post or s.DEFAULT_QUOTES_PER_POST, s.MAX_QUOTES_PER_POST)
        opt = ScrapeOptions(
            posts_limit=posts_limit,
            fetch_replies=req.fetch_replies,
            reply_pages=math.ceil(replies_per_post / s.REPLIES_PAGE_SIZE),
            fetch_retweeters=req.fetch_retweeters,
            retweeter_pages=retweeter_pages,
            fetch_quotes=req.fetch_quotes,
            quote_pages=math.ceil(quotes_per_post / s.QUOTES_PAGE_SIZE),
            force_refresh=req.force_refresh,
            cache_only=req.cache_only,
        )
        shown = {
            "posts_limit": posts_limit,
            "top_n": top_n,
            "replies_per_post": replies_per_post,
            "retweeter_pages": retweeter_pages,
            "fetch_quotes": req.fetch_quotes,
            "quotes_per_post": quotes_per_post,
            "force_refresh": req.force_refresh,
            "cache_only": req.cache_only,
        }
        return opt, top_n, shown

    def _stats(self) -> tuple[int, int, int]:
        return (
            self.client.stats["requests"],
            self.client.stats["credits_estimate"],
            self.x.stats["requests"] if self.x else 0,
        )

    async def plan(self, req: AnalysisRequest) -> dict:
        """Cost estimate from what Mongo already holds. Spends nothing."""
        opt, top_n, shown = self.resolve(req)
        rows = [await self.scraper.estimate(u, opt) for u in req.usernames]
        return {
            "options": shown,
            "users": rows,
            "twitterapi_calls": sum(r["twitterapi_calls"] for r in rows),
            "official_x_calls": sum(r["official_x_calls"] for r in rows),
            "credits_estimate": sum(r["credits_estimate"] for r in rows),
            "note": "Estimate only. 0 calls = fully served from MongoDB.",
        }

    async def run(self, req: AnalysisRequest, progress: Callable[[str], None]) -> AnalysisResult:
        opt, top_n, shown = self.resolve(req)
        req0, cr0, x0 = self._stats()

        entries: dict[str, dict] = {}
        from_cache: dict[str, bool] = {}
        for i, username in enumerate(req.usernames, 1):  # sequential, one by one
            progress(f"[{i}/{len(req.usernames)}] @{username}")
            before = self._stats()
            entries[username] = await self.scraper.ensure_user(username, opt, progress)
            after = self._stats()
            from_cache[username] = after[0] == before[0] and after[2] == before[2]

        progress("building interaction graph")
        req1, cr1, x1 = self._stats()
        return build_analysis(
            entries,
            posts_limit=opt.posts_limit,
            top_n=top_n,
            fetch_replies=req.fetch_replies,
            fetch_retweeters=req.fetch_retweeters,
            include_posts=req.include_posts,
            served_from_cache=from_cache,
            api_requests=req1 - req0,
            credits=cr1 - cr0,
            settings=self.s,
            options=shown,
            official_requests=x1 - x0,
        )
