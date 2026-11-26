import re
from datetime import datetime, timezone
from typing import Any, Optional

_USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{1,15}$")
_TW_DATE = "%a %b %d %H:%M:%S %z %Y"


def normalize_username(raw: str) -> str:
    u = (raw or "").strip()
    u = re.sub(r"^https?://(www\.)?(x|twitter)\.com/", "", u, flags=re.I)
    u = u.split("?")[0].split("/")[0].lstrip("@").strip()
    if not _USERNAME_RE.match(u):
        raise ValueError(f"Invalid X username: {raw!r}")
    return u.lower()


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def to_iso(value: Optional[str]) -> Optional[str]:
    """'Tue Dec 10 07:00:30 +0000 2024' -> ISO 8601. Unknown formats pass through."""
    if not value:
        return None
    try:
        return datetime.strptime(value, _TW_DATE).astimezone(timezone.utc).isoformat(
            timespec="seconds"
        )
    except ValueError:
        return value


def _s(v: Any) -> Optional[str]:
    return str(v) if v not in (None, "") else None


def slim_user(u: Optional[dict]) -> dict:
    if not u:
        return {}
    return {
        "id": _s(u.get("id")),
        "userName": u.get("userName"),
        "name": u.get("name"),
        "profilePicture": u.get("profilePicture"),
        "isBlueVerified": u.get("isBlueVerified"),
        "followers": u.get("followers"),
    }


def _ref(t: Optional[dict]) -> Optional[dict]:
    if not t:
        return None
    return {
        "id": _s(t.get("id")),
        "url": t.get("url"),
        "author": slim_user(t.get("author")),
    }


def slim_tweet(t: dict) -> dict:
    """Keep only what interaction analysis needs (small cache files)."""
    ents = t.get("entities") or {}
    return {
        "id": _s(t.get("id")),
        "url": t.get("url"),
        "text": t.get("text") or "",
        "createdAt": to_iso(t.get("createdAt")),
        "isReply": bool(t.get("isReply")),
        "inReplyToId": _s(t.get("inReplyToId")),
        "inReplyToUserId": _s(t.get("inReplyToUserId")),
        "inReplyToUsername": t.get("inReplyToUsername") or None,
        "conversationId": _s(t.get("conversationId")),
        "likeCount": t.get("likeCount") or 0,
        "retweetCount": t.get("retweetCount") or 0,
        "replyCount": t.get("replyCount") or 0,
        "quoteCount": t.get("quoteCount") or 0,
        "viewCount": t.get("viewCount") or 0,
        "author": slim_user(t.get("author")),
        "mentions": [
            {"id": _s(m.get("id_str")), "userName": m.get("screen_name")}
            for m in (ents.get("user_mentions") or [])
        ],
        "retweeted": _ref(t.get("retweeted_tweet")),
        "quoted": _ref(t.get("quoted_tweet")),
    }


def build_profile(data: dict, about: Optional[dict]) -> dict:
    bio = data.get("profile_bio") or {}
    url_entities = (((bio.get("entities") or {}).get("url") or {}).get("urls")) or []
    website = url_entities[0].get("expanded_url") if url_entities else None
    ap = (about or {}).get("about_profile") or {}
    changes = (ap.get("username_changes") or {}).get("count")
    return {
        "user_id": _s(data.get("id")),
        "username": data.get("userName"),
        "name": data.get("name"),
        "bio": data.get("description"),
        "location": data.get("location"),
        "website": website,
        "profile_url": data.get("url"),
        "profile_picture": data.get("profilePicture"),
        "banner": data.get("coverPicture"),
        "followers": data.get("followers"),
        "following": data.get("following"),
        "posts_count": data.get("statusesCount"),
        "likes_given_count": data.get("favouritesCount"),
        "media_count": data.get("mediaCount"),
        "created_at": data.get("createdAt"),
        "verified_blue": data.get("isBlueVerified"),
        "verified_type": data.get("verifiedType") or None,
        "protected": data.get("protected"),
        "unavailable": data.get("unavailable"),
        "unavailable_reason": data.get("unavailableReason") or data.get("message") or None,
        "pinned_tweet_ids": data.get("pinnedTweetIds") or [],
        "username_changes": int(changes) if str(changes or "").isdigit() else None,
        "account_based_in": ap.get("account_based_in"),
    }


def build_profile_from_x(d: dict) -> dict:
    """Official X API v2 user object -> our profile shape."""
    pm = d.get("public_metrics") or {}
    urls = (((d.get("entities") or {}).get("url") or {}).get("urls")) or []
    pic = d.get("profile_image_url")
    if pic:
        pic = pic.replace("_normal.", "_400x400.")  # bigger picture, same file family
    pinned = d.get("pinned_tweet_id")
    vtype = d.get("verified_type")
    return {
        "user_id": _s(d.get("id")),
        "username": d.get("username"),
        "name": d.get("name"),
        "bio": d.get("description"),
        "location": d.get("location"),
        "website": (urls[0].get("expanded_url") if urls else None) or d.get("url") or None,
        "profile_url": f"https://x.com/{d['username']}" if d.get("username") else None,
        "profile_picture": pic,
        "banner": None,  # not offered by X API v2
        "followers": pm.get("followers_count"),
        "following": pm.get("following_count"),
        "posts_count": pm.get("tweet_count"),
        "likes_given_count": pm.get("like_count"),
        "media_count": pm.get("media_count"),
        "created_at": d.get("created_at"),
        "verified_blue": d.get("verified"),
        "verified_type": vtype if vtype not in (None, "", "none") else None,
        "protected": d.get("protected"),
        "unavailable": False,
        "unavailable_reason": None,
        "pinned_tweet_ids": [str(pinned)] if pinned else [],
        "username_changes": None,
        "account_based_in": None,
    }
