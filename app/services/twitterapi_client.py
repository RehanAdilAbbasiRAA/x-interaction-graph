import asyncio
import logging
from typing import Optional

import httpx

from app.config import Settings
from app.db import Usage
from app.utils.rate_limiter import RateLimiter

log = logging.getLogger(__name__)

# auth / credits problems: retrying or continuing is pointless
FATAL_STATUS = {401, 402, 403}


class TwitterAPIError(Exception):
    def __init__(self, status_code: int, message: str):
        super().__init__(f"[{status_code}] {message}")
        self.status_code = status_code
        self.message = message

    @property
    def fatal(self) -> bool:
        return self.status_code in FATAL_STATUS


class BudgetExceededError(TwitterAPIError):
    """DAILY_CREDIT_BUDGET reached. Scraping stops, cached data is still served."""

    def __init__(self, message: str):
        super().__init__(402, message)


class TwitterAPIClient:
    """Thin twitterapi.io wrapper. Every request goes through the global rate limiter
    and is counted in MongoDB (`usage`) so DAILY_CREDIT_BUDGET works across restarts."""

    def __init__(self, settings: Settings, limiter: RateLimiter, usage: Optional[Usage] = None):
        self.s = settings
        self.limiter = limiter
        self.usage = usage
        self._http = httpx.AsyncClient(
            base_url=settings.TWITTERAPI_BASE_URL,
            headers={
                "X-API-Key": settings.TWITTERAPI_IO_API_KEY,
                "Accept": "application/json",
            },
            timeout=settings.HTTP_TIMEOUT_SECONDS,
        )
        # credits_estimate = rough: min 15 credits / request, 15 per tweet, 18 per profile
        self.stats = {"requests": 0, "credits_estimate": 0}

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _spend(self, n_items: int, unit: int) -> None:
        credits = max(15, n_items * unit)
        self.stats["credits_estimate"] += credits
        if self.usage:
            try:
                await self.usage.add(1, credits)
            except Exception:  # noqa: BLE001  bookkeeping must never lose paid data
                log.warning("usage counter write failed", exc_info=True)

    async def _check_budget(self) -> None:
        if not (self.usage and self.usage.budget):
            return
        today = await self.usage.today()
        if today["credits_estimate"] >= self.usage.budget:
            raise BudgetExceededError(
                f"DAILY_CREDIT_BUDGET {self.usage.budget} reached "
                f"(~{today['credits_estimate']} credits used today, UTC). Cached data still served."
            )

    async def _get(self, path: str, params: dict) -> dict:
        if not self.s.TWITTERAPI_IO_API_KEY:
            raise TwitterAPIError(401, "TWITTERAPI_IO_API_KEY missing in .env")
        await self._check_budget()
        params = {k: v for k, v in params.items() if v is not None}
        last_err: Optional[Exception] = None
        for attempt in range(self.s.MAX_RETRIES + 1):
            await self.limiter.wait()
            try:
                resp = await self._http.get(path, params=params)
            except httpx.TransportError as exc:
                last_err = TwitterAPIError(0, f"network error: {exc!r}")
                log.warning("%s network error (attempt %d): %r", path, attempt + 1, exc)
                await asyncio.sleep(2 * (attempt + 1))
                continue
            self.stats["requests"] += 1

            if resp.status_code == 429:
                last_err = TwitterAPIError(429, "rate limited")
                wait = max(10.0, self.s.REQUEST_INTERVAL_SECONDS * 2)
                log.warning("%s 429, sleeping %.0fs", path, wait)
                await asyncio.sleep(wait)
                continue
            if resp.status_code >= 500:
                last_err = TwitterAPIError(resp.status_code, resp.text[:200])
                await asyncio.sleep(2 * (attempt + 1))
                continue
            if resp.status_code != 200:
                raise TwitterAPIError(resp.status_code, resp.text[:300])

            body = resp.json()
            if isinstance(body, dict) and body.get("status") == "error":
                raise TwitterAPIError(400, body.get("msg") or body.get("message") or "error")
            return body
        raise last_err or TwitterAPIError(0, "request failed")

    @staticmethod
    def _page(body: dict, key: str = "tweets") -> tuple[list[dict], bool, str]:
        items = body.get(key) or (body.get("data") or {}).get(key) or []
        return items, bool(body.get("has_next_page")), body.get("next_cursor") or ""

    # ---------- user (fallback only: profiles normally come from official X API) ----------
    async def get_user_info(self, username: str) -> dict:
        body = await self._get("/twitter/user/info", {"userName": username})
        await self._spend(1, 18)
        return body.get("data") or {}

    async def get_user_about(self, username: str) -> dict:
        body = await self._get("/twitter/user_about", {"userName": username})
        await self._spend(1, 18)
        return body.get("data") or {}

    # ---------- timeline ----------
    async def get_last_tweets(
        self,
        *,
        user_id: Optional[str],
        username: str,
        cursor: str = "",
        include_replies: bool = True,
    ) -> tuple[list[dict], bool, str]:
        body = await self._get(
            "/twitter/user/last_tweets",
            {
                "userId": user_id,
                "userName": None if user_id else username,
                "cursor": cursor,
                "includeReplies": include_replies,
            },
        )
        tweets, has_next, nxt = self._page(body)
        await self._spend(len(tweets), 15)
        return tweets, has_next, nxt

    # ---------- per-tweet endpoints ----------
    async def get_tweet_replies(
        self, tweet_id: str, cursor: str = ""
    ) -> tuple[list[dict], bool, str]:
        """Replies V2: 20 per page, sorted by REPLIES_QUERY_TYPE (default Latest = newest first)."""
        body = await self._get(
            "/twitter/tweet/replies/v2",
            {"tweetId": tweet_id, "cursor": cursor, "queryType": self.s.REPLIES_QUERY_TYPE},
        )
        tweets, has_next, nxt = self._page(body)
        await self._spend(len(tweets), 15)
        return tweets, has_next, nxt

    async def get_tweet_retweeters(
        self, tweet_id: str, cursor: str = ""
    ) -> tuple[list[dict], bool, str]:
        body = await self._get(
            "/twitter/tweet/retweeters", {"tweetId": tweet_id, "cursor": cursor}
        )
        users, has_next, nxt = self._page(body, "users")
        await self._spend(len(users), 15)
        return users, has_next, nxt

    async def get_tweet_quotes(
        self, tweet_id: str, cursor: str = ""
    ) -> tuple[list[dict], bool, str]:
        """Quote tweets of a tweet: exactly 20 per page, newest first."""
        body = await self._get("/twitter/tweet/quotes", {"tweetId": tweet_id, "cursor": cursor})
        tweets, has_next, nxt = self._page(body)
        await self._spend(len(tweets), 15)
        return tweets, has_next, nxt

    async def get_thread_context(
        self, tweet_id: str, cursor: str = ""
    ) -> tuple[list[dict], bool, str]:
        """NOT used by the pipeline (needs a tweet id, page size varies). Ready for later."""
        body = await self._get(
            "/twitter/tweet/thread_context", {"tweetId": tweet_id, "cursor": cursor}
        )
        tweets, has_next, nxt = self._page(body)
        await self._spend(len(tweets), 15)
        return tweets, has_next, nxt
