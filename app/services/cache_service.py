"""MongoDB cache. Every API page is written as soon as it arrives (paid data never lost).

`load()` rebuilds the same `entry` dict the graph code always used:
  {username, profile, posts[newest first], enrichment{post_id: replies/retweeters/quotes + flags}, ...}
"""
import asyncio
import logging
from datetime import datetime, timezone
from typing import Optional

from app.db import Mongo
from app.utils.helpers import now_iso

log = logging.getLogger(__name__)
KINDS = ("replies", "retweeters", "quotes")
_DROP = ("_id", "owner", "post_id", "seq", "fetched_at")


def _clean(doc: dict) -> dict:
    return {k: v for k, v in doc.items() if k not in _DROP}


class CacheService:
    def __init__(self, mongo: Mongo, ttl_hours: float = 0):
        self.m = mongo
        self.ttl_hours = ttl_hours
        self._locks: dict[str, asyncio.Lock] = {}

    def lock(self, username: str) -> asyncio.Lock:
        return self._locks.setdefault(username, asyncio.Lock())

    def _coll(self, kind: str):
        return getattr(self.m, kind)

    # ---------------- profile doc ----------------
    async def get_profile_doc(self, username: str) -> Optional[dict]:
        return await self.m.profiles.find_one({"_id": username.lower()})

    async def save_profile_doc(self, username: str, **fields) -> None:
        """Upsert. Dotted keys allowed (e.g. **{"profile.username_changes": 2})."""
        u = username.lower()
        defaults = {
            "username": u,
            "created_at": now_iso(),
            "profile": None,
            "about_fetched": False,
            "timeline": {"next_cursor": "", "exhausted": False},
            "warnings": [],
        }
        fields["updated_at"] = now_iso()
        top = {k.split(".")[0] for k in fields}
        on_insert = {k: v for k, v in defaults.items() if k not in top}
        await self.m.profiles.update_one(
            {"_id": u}, {"$set": fields, "$setOnInsert": on_insert}, upsert=True
        )

    async def add_warning(self, username: str, msg: str) -> None:
        await self.m.profiles.update_one(
            {"_id": username.lower()}, {"$addToSet": {"warnings": msg}}
        )

    def expired(self, doc: dict) -> bool:
        if self.ttl_hours <= 0:
            return False
        created = datetime.fromisoformat(doc["created_at"])
        return (datetime.now(timezone.utc) - created).total_seconds() / 3600 > self.ttl_hours

    # ---------------- posts ----------------
    async def count_posts(self, username: str) -> int:
        return await self.m.posts.count_documents({"owner": username.lower()})

    async def get_posts(self, username: str, limit: int) -> list[dict]:
        rows = (
            await self.m.posts.find({"owner": username.lower()})
            .sort("seq", 1)
            .limit(limit)
            .to_list(None)
        )
        return [_clean(r) for r in rows]

    async def add_posts(self, username: str, posts: list[dict]) -> int:
        """Append new tweets keeping API order (newest first). Returns how many were new."""
        if not posts:
            return 0
        owner = username.lower()
        before = await self.count_posts(owner)
        last = await self.m.posts.find({"owner": owner}).sort("seq", -1).limit(1).to_list(1)
        seq = last[0]["seq"] + 1 if last else 0
        for p in posts:  # insert-if-absent: re-fetched tweets never overwrite or duplicate
            doc = {**p, "owner": owner, "seq": seq, "fetched_at": now_iso()}
            await self.m.posts.update_one(
                {"_id": f"{owner}:{p['id']}"}, {"$setOnInsert": doc}, upsert=True
            )
            seq += 1
        return await self.count_posts(owner) - before

    # ---------------- replies / retweeters / quotes ----------------
    async def add_items(self, kind: str, username: str, post_id: str, items: list[dict]) -> None:
        coll = self._coll(kind)
        for it in items:
            if not it.get("id"):
                continue
            doc = {**it, "owner": username.lower(), "post_id": post_id, "fetched_at": now_iso()}
            await coll.update_one(
                {"_id": f"{post_id}:{it['id']}"}, {"$setOnInsert": doc}, upsert=True
            )

    async def count_items(self, kind: str, username: str, post_id: str) -> int:
        return await self._coll(kind).count_documents(
            {"owner": username.lower(), "post_id": post_id}
        )

    async def get_states(self, username: str, post_ids: list[str]) -> dict[tuple[str, str], dict]:
        if not post_ids:
            return {}
        rows = await self.m.fetch_state.find(
            {"owner": username.lower(), "post_id": {"$in": post_ids}}
        ).to_list(None)
        return {(r["kind"], r["post_id"]): r for r in rows}

    async def set_state(self, kind: str, username: str, post_id: str, st: dict) -> None:
        doc = {
            "owner": username.lower(),
            "kind": kind,
            "post_id": post_id,
            "cursor": st.get("cursor", ""),
            "pages": st.get("pages", 0),
            "has_next": bool(st.get("has_next")),
            "done": bool(st.get("done")),
            "error": st.get("error"),
            "updated_at": now_iso(),
        }
        await self.m.fetch_state.update_one({"_id": f"{kind}:{post_id}"}, {"$set": doc}, upsert=True)

    # ---------------- read model for graph ----------------
    async def load(self, username: str, limit: int) -> Optional[dict]:
        u = username.lower()
        prof = await self.get_profile_doc(u)
        if not prof or not prof.get("profile"):
            return None
        posts = await self.get_posts(u, limit)
        ids = [p["id"] for p in posts]
        enrichment: dict[str, dict] = {}
        if ids:
            for kind in KINDS:
                docs = await self._coll(kind).find(
                    {"owner": u, "post_id": {"$in": ids}}
                ).to_list(None)
                for d in docs:
                    enrichment.setdefault(d["post_id"], {}).setdefault(kind, []).append(_clean(d))
            for (kind, pid), st in (await self.get_states(u, ids)).items():
                e = enrichment.setdefault(pid, {})
                e.setdefault(kind, [])
                e[f"{kind}_done"] = True  # an attempt exists; cursor state says how far
                e[f"{kind}_truncated"] = bool(st.get("has_next")) and not st.get("done")
                if st.get("error"):
                    e[f"{kind}_error"] = st["error"]
        return {
            "username": u,
            "created_at": prof.get("created_at"),
            "updated_at": prof.get("updated_at"),
            "profile": prof["profile"],
            "about_fetched": prof.get("about_fetched", False),
            "posts": posts,
            "timeline": prof.get("timeline") or {"next_cursor": "", "exhausted": False},
            "enrichment": enrichment,
            "warnings": list(prof.get("warnings") or []),
        }

    # ---------------- housekeeping ----------------
    async def delete(self, username: str) -> bool:
        u = username.lower()
        for name in ("posts", "replies", "retweeters", "quotes", "fetch_state"):
            await getattr(self.m, name).delete_many({"owner": u})
        res = await self.m.profiles.delete_one({"_id": u})
        return res.deleted_count > 0

    async def list(self) -> list[dict]:
        out = []
        for p in await self.m.profiles.find({}).sort("_id", 1).to_list(None):
            u = p["_id"]
            counts = {
                k: await self._coll(k).count_documents({"owner": u}) for k in KINDS
            }
            out.append(
                {
                    "username": u,
                    "created_at": p.get("created_at"),
                    "updated_at": p.get("updated_at"),
                    "posts_cached": await self.count_posts(u),
                    "timeline_exhausted": (p.get("timeline") or {}).get("exhausted"),
                    "replies_cached": counts["replies"],
                    "retweeters_cached": counts["retweeters"],
                    "quotes_cached": counts["quotes"],
                    "profile_cached": bool(p.get("profile")),
                }
            )
        return out
