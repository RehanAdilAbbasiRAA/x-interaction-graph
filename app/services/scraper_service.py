import logging
import math
from dataclasses import dataclass
from typing import Awaitable, Callable, Optional

from app.config import Settings
from app.services.cache_service import CacheService
from app.services.twitterapi_client import BudgetExceededError, TwitterAPIClient, TwitterAPIError
from app.services.x_api_client import XAPIClient, XAPIError, XUserNotFound
from app.utils.helpers import build_profile, slim_tweet, slim_user

log = logging.getLogger(__name__)
Progress = Callable[[str], None]
RETWEETER_PAGE_SIZE = 100  # ~100 users per retweeters page (estimate only)


class UserNotFoundError(Exception):
    pass


class NotCachedError(Exception):
    pass


@dataclass
class ScrapeOptions:
    posts_limit: int
    fetch_replies: bool = True
    reply_pages: int = 3  # x20 = replies per post
    fetch_retweeters: bool = True
    retweeter_pages: int = 2
    fetch_quotes: bool = False
    quote_pages: int = 1
    force_refresh: bool = False
    cache_only: bool = False


def _needs(st: Optional[dict], max_pages: int) -> bool:
    """True when this (endpoint, post) still has pages to fetch under the current cap."""
    return st is None or (not st.get("done") and st.get("pages", 0) < max_pages)


class ScraperService:
    """Profile + posts + replies + retweeters + quotes. Mongo first, API only for gaps.

    Every endpoint pages with a saved cursor, so raising a limit later (60 -> 120 replies)
    fetches only the missing pages and never re-reads what is cached.
    """

    def __init__(
        self,
        client: TwitterAPIClient,
        cache: CacheService,
        settings: Settings,
        x_client: Optional[XAPIClient] = None,
    ):
        self.client = client
        self.cache = cache
        self.s = settings
        self.x = x_client

    # ------------------------------------------------------------------ entry
    async def ensure_user(self, username: str, opt: ScrapeOptions, progress: Progress) -> dict:
        async with self.cache.lock(username):
            doc = await self.cache.get_profile_doc(username)
            if doc and (opt.force_refresh or self.cache.expired(doc)):
                progress(f"@{username}: clearing cache ({'force_refresh' if opt.force_refresh else 'expired'})")
                await self.cache.delete(username)

            if opt.cache_only:
                entry = await self.cache.load(username, opt.posts_limit)
                if not entry:
                    raise NotCachedError(f"@{username} not in cache (cache_only=true)")
                progress(f"@{username}: served from cache only")
                return entry

            budget_err: Optional[BudgetExceededError] = None
            try:
                await self._ensure_profile(username, progress)
                await self._ensure_posts(username, opt.posts_limit, progress)
                await self._ensure_enrichment(username, opt, progress)
            except BudgetExceededError as exc:
                budget_err = exc
                progress(f"@{username}: {exc.message}")

            entry = await self.cache.load(username, opt.posts_limit)
            if entry is None:
                raise budget_err or NotCachedError(f"@{username}: nothing cached")
            if budget_err:
                msg = f"@{username}: stopped early, {budget_err.message}"
                entry["warnings"].append(msg)
                await self.cache.add_warning(username, msg)
            return entry

    # ---------------------------------------------------------------- profile
    async def _ensure_profile(self, username: str, progress: Progress) -> None:
        doc = await self.cache.get_profile_doc(username)
        if not doc or not doc.get("profile"):
            progress(f"@{username}: fetching profile")
            profile = await self._fetch_profile(username)
            warns = []
            if profile.get("unavailable"):
                warns.append(f"@{username} unavailable: {profile.get('unavailable_reason')}")
            if profile.get("protected"):
                warns.append(f"@{username} is protected: posts not readable")
            await self.cache.save_profile_doc(username, profile=profile, warnings=warns)
            doc = await self.cache.get_profile_doc(username)

        if self.s.FETCH_ABOUT and doc and not doc.get("about_fetched"):
            progress(f"@{username}: fetching about/username history")
            fields: dict = {"about_fetched": True}
            try:
                about = await self.client.get_user_about(username)
                p = build_profile({}, about)
                fields["profile.username_changes"] = p["username_changes"]
                fields["profile.account_based_in"] = p["account_based_in"]
            except TwitterAPIError as exc:
                if exc.fatal:
                    raise
                await self.cache.add_warning(username, f"@{username}: about endpoint failed ({exc.message})")
            await self.cache.save_profile_doc(username, **fields)

    async def _fetch_profile(self, username: str) -> dict:
        """Official X API first (no twitterapi.io credits). twitterapi.io only as fallback."""
        if self.x and self.x.configured:
            try:
                return await self.x.get_profile(username)
            except XUserNotFound as exc:
                raise UserNotFoundError(f"@{username} not found on X: {exc.message}") from exc
            except XAPIError as exc:
                log.warning("official X API failed for @%s (%s); falling back to twitterapi.io", username, exc)
        data = await self.client.get_user_info(username)
        if not data or not data.get("userName"):
            raise UserNotFoundError(f"@{username} not found")
        return build_profile(data, None)

    # ------------------------------------------------------------------ posts
    async def _ensure_posts(self, username: str, limit: int, progress: Progress) -> None:
        doc = await self.cache.get_profile_doc(username) or {}
        tl = dict(doc.get("timeline") or {"next_cursor": "", "exhausted": False})
        user_id = (doc.get("profile") or {}).get("user_id")
        have = await self.cache.count_posts(username)
        while have < limit and not tl["exhausted"]:
            progress(f"@{username}: fetching posts ({have}/{limit})")
            tweets, has_next, cursor = await self.client.get_last_tweets(
                user_id=user_id, username=username, cursor=tl["next_cursor"], include_replies=True
            )
            added = await self.cache.add_posts(
                username, [slim_tweet(t) for t in tweets if t.get("id")]
            )
            have += added
            tl = {
                "next_cursor": cursor,
                "exhausted": (not has_next) or not tweets or added == 0,
            }
            await self.cache.save_profile_doc(username, timeline=tl)  # cursor saved per page

        if have == 0:
            prof = doc.get("profile") or {}
            msg = f"@{username}: 0 posts returned"
            if prof.get("posts_count"):
                msg += (
                    f" (profile says {prof['posts_count']} posts; account may be hidden from"
                    " search or protected)"
                )
            await self.cache.add_warning(username, msg)

    # ------------------------------------------- replies / retweeters / quotes
    def _own_original_posts(self, username: str, posts: list[dict]) -> list[dict]:
        # only original posts can have replies fetched / be retweeted / be quoted
        return [
            p
            for p in posts
            if not p["isReply"]
            and not p["retweeted"]
            and (p["author"].get("userName") or "").lower() == username
        ]

    def _plan(self, opt: ScrapeOptions):
        """(kind, enabled, count_field, max_pages, fetch_fn, slimmer)"""
        return [
            ("replies", opt.fetch_replies, "replyCount", opt.reply_pages,
             self.client.get_tweet_replies, slim_tweet),
            ("retweeters", opt.fetch_retweeters, "retweetCount", opt.retweeter_pages,
             self.client.get_tweet_retweeters, slim_user),
            ("quotes", opt.fetch_quotes, "quoteCount", opt.quote_pages,
             self.client.get_tweet_quotes, slim_tweet),
        ]

    async def _ensure_enrichment(self, username: str, opt: ScrapeOptions, progress: Progress) -> None:
        plan = [x for x in self._plan(opt) if x[1]]
        if not plan:
            return
        posts = await self.cache.get_posts(username, opt.posts_limit)
        targets = self._own_original_posts(username, posts)
        states = await self.cache.get_states(username, [p["id"] for p in targets])

        todo = [
            (p, kind, mx, fn, slim)
            for p in targets
            for kind, _, field, mx, fn, slim in plan
            if p[field] > 0 and _needs(states.get((kind, p["id"])), mx)
        ]
        for i, (p, kind, mx, fn, slim) in enumerate(todo, 1):
            progress(f"@{username}: {kind} {i}/{len(todo)} (post {p['id']})")
            await self._page_through(kind, username, p["id"], mx, fn, slim, states.get((kind, p["id"])))

    async def _page_through(
        self,
        kind: str,
        username: str,
        post_id: str,
        max_pages: int,
        fetch_page: Callable[[str, str], Awaitable[tuple[list[dict], bool, str]]],
        slim: Callable[[dict], dict],
        st: Optional[dict],
    ) -> None:
        st = dict(st) if st else {"cursor": "", "pages": 0, "has_next": True, "done": False}
        try:
            while st["pages"] < max_pages and not st["done"]:
                items, has_next, cursor = await fetch_page(post_id, st["cursor"])
                await self.cache.add_items(kind, username, post_id, [slim(i) for i in items])
                st.update(
                    pages=st["pages"] + 1,
                    cursor=cursor,
                    has_next=has_next,
                    done=(not has_next) or not items,
                )
                await self.cache.set_state(kind, username, post_id, st)  # resume point per page
        except TwitterAPIError as exc:
            if exc.fatal:  # includes BudgetExceededError; state of finished pages is already saved
                raise
            # non-fatal: mark done so the same broken call never burns credits again
            st.update(done=True, error=exc.message)
            await self.cache.set_state(kind, username, post_id, st)
            await self.cache.add_warning(username, f"{kind} failed for post {post_id}: {exc.message}")

    # --------------------------------------------------------------- estimate
    async def estimate(self, username: str, opt: ScrapeOptions) -> dict:
        """What would this run cost, given what Mongo already holds? Spends nothing."""
        u = username.lower()
        doc = None if opt.force_refresh else await self.cache.get_profile_doc(u)
        calls = {"twitterapi": 0, "official_x": 0}
        credits = 0
        notes: list[str] = []
        if opt.force_refresh:
            notes.append("force_refresh: everything would be fetched again")

        if not doc or not doc.get("profile"):
            if self.x and self.x.configured:
                calls["official_x"] += 1
            else:
                calls["twitterapi"] += 1
                credits += 18
        if self.s.FETCH_ABOUT and not (doc or {}).get("about_fetched"):
            calls["twitterapi"] += 1
            credits += 18

        have = 0 if opt.force_refresh else await self.cache.count_posts(u)
        exhausted = bool(doc and (doc.get("timeline") or {}).get("exhausted"))
        missing = max(0, opt.posts_limit - have)
        if missing and not exhausted:
            pages = math.ceil(missing / 20)
            calls["twitterapi"] += pages
            credits += max(15 * pages, missing * 15)

        posts = [] if opt.force_refresh else await self.cache.get_posts(u, opt.posts_limit)
        targets = self._own_original_posts(u, posts)
        states = await self.cache.get_states(u, [p["id"] for p in targets])
        sizes = {"replies": self.s.REPLIES_PAGE_SIZE, "retweeters": RETWEETER_PAGE_SIZE,
                 "quotes": self.s.QUOTES_PAGE_SIZE}
        for p in targets:
            for kind, enabled, field, mx, _, _ in self._plan(opt):
                st = states.get((kind, p["id"]))
                if not enabled or p[field] <= 0 or not _needs(st, mx):
                    continue
                size = sizes[kind]
                want = min(p[field], mx * size)
                got = await self.cache.count_items(kind, u, p["id"]) if st else 0
                rem = max(0, want - got)
                pages = max(1, math.ceil(rem / size))
                calls["twitterapi"] += pages
                credits += max(15 * pages, rem * 15)
        if missing and not exhausted:
            notes.append(
                f"{missing} posts not cached yet: their replies/retweeters are NOT in this estimate"
            )
        return {
            "username": u,
            "posts_cached": have,
            "twitterapi_calls": calls["twitterapi"],
            "official_x_calls": calls["official_x"],
            "credits_estimate": credits,
            "notes": notes,
        }
