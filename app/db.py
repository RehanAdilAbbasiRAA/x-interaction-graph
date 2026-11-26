"""All MongoDB wiring lives here. Collections + indexes are created on startup.

Database (MONGO_DB, default x_interaction_graph):
  profiles     _id=username   profile, timeline cursor, warnings
  posts        _id=owner:id   one user's timeline tweets, `seq` keeps API order (newest first)
  replies      _id=post:id    replies under one of the owner's posts
  retweeters   _id=post:uid   users who retweeted one of the owner's posts
  quotes       _id=post:id    quote tweets of one of the owner's posts
  fetch_state  _id=kind:post  per-(endpoint, post) cursor + pages fetched -> resume, never refetch
  usage        _id=YYYY-MM-DD requests + estimated credits per UTC day
"""
import inspect
import logging
import re
from datetime import datetime, timezone
from typing import Any, Optional

from app.utils.helpers import now_iso

log = logging.getLogger(__name__)

# collection -> list of index key specs (besides _id)
COLLECTIONS: dict[str, list[list[tuple[str, int]]]] = {
    "profiles": [],
    "posts": [[("owner", 1), ("seq", 1)]],
    "replies": [[("owner", 1), ("post_id", 1)]],
    "retweeters": [[("owner", 1), ("post_id", 1)]],
    "quotes": [[("owner", 1), ("post_id", 1)]],
    "fetch_state": [[("owner", 1), ("post_id", 1)]],
    "usage": [],
}


def safe_uri(uri: str) -> str:
    """Hide user:password in logs."""
    return re.sub(r"//[^@/]+@", "//***@", uri)


class Mongo:
    def __init__(self, uri: str, db_name: str, client: Any = None):
        if client is None:
            if uri.startswith("mongomock://"):  # dev/test only: in-memory, needs mongomock-motor
                from mongomock_motor import AsyncMongoMockClient

                client = AsyncMongoMockClient()
                self._injected = True
            else:
                from pymongo import AsyncMongoClient

                client = AsyncMongoClient(uri, serverSelectionTimeoutMS=5000)
                self._injected = False
        else:
            self._injected = True
        self.uri, self.db_name, self.client = uri, db_name, client
        self.db = client[db_name]
        self.profiles = self.db["profiles"]
        self.posts = self.db["posts"]
        self.replies = self.db["replies"]
        self.retweeters = self.db["retweeters"]
        self.quotes = self.db["quotes"]
        self.fetch_state = self.db["fetch_state"]
        self.usage = self.db["usage"]

    async def init(self) -> None:
        if not self._injected:
            try:
                await self.client.admin.command("ping")
            except Exception as exc:  # noqa: BLE001
                raise RuntimeError(
                    f"cannot reach MongoDB at {safe_uri(self.uri)}: {exc}. Is mongod running?"
                ) from exc
        existing = set(await self.db.list_collection_names())
        for name, indexes in COLLECTIONS.items():
            if name not in existing:
                await self.db.create_collection(name)
                log.info("created collection %s.%s", self.db_name, name)
            for keys in indexes:
                await self.db[name].create_index(keys)

    async def close(self) -> None:
        r = self.client.close()
        if inspect.isawaitable(r):
            await r


class Usage:
    """Per-day request + credit counter (feeds DAILY_CREDIT_BUDGET)."""

    def __init__(self, mongo: Mongo, budget: int = 0):
        self.coll = mongo.usage
        self.budget = budget

    @staticmethod
    def day() -> str:
        return datetime.now(timezone.utc).strftime("%Y-%m-%d")

    async def add(self, requests: int, credits: int) -> None:
        await self.coll.update_one(
            {"_id": self.day()},
            {"$inc": {"requests": requests, "credits": credits}, "$set": {"updated_at": now_iso()}},
            upsert=True,
        )

    async def today(self) -> dict:
        doc: Optional[dict] = await self.coll.find_one({"_id": self.day()}) or {}
        return {
            "day": self.day(),
            "requests": doc.get("requests", 0),
            "credits_estimate": doc.get("credits", 0),
            "daily_credit_budget": self.budget,
            "budget_left": max(0, self.budget - doc.get("credits", 0)) if self.budget else None,
        }
