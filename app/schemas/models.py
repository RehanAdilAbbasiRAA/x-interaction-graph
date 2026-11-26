from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, field_validator

from app.utils.helpers import normalize_username

InteractionType = Literal["reply", "retweet", "quote", "mention"]


# ---------------- request ----------------
class AnalysisRequest(BaseModel):
    usernames: list[str] = Field(..., min_length=1, description="X usernames (suspects). 2 now, more later.")
    posts_limit: Optional[int] = Field(None, ge=1, le=1000, description="Posts per user (max 1000). Default from .env")
    top_n: Optional[int] = Field(None, ge=1, le=50, description="Top interactors per user (capped by MAX_TOP_N). Pure read: costs nothing")
    fetch_replies: bool = True
    replies_per_post: Optional[int] = Field(None, ge=1, le=1000, description="Replies kept per post, 20 per page (default 60). Raise later: only missing pages are fetched")
    fetch_retweeters: bool = True
    retweeter_pages: Optional[int] = Field(None, ge=1, le=50, description="Retweeter pages per post, ~100 users each (default 2)")
    fetch_quotes: bool = Field(False, description="Also fetch quote tweets of each post (20 per page, extra credits)")
    quotes_per_post: Optional[int] = Field(None, ge=1, le=500, description="Quote tweets kept per post (default 20)")
    force_refresh: bool = Field(False, description="Ignore cache, re-scrape (costs credits)")
    cache_only: bool = Field(False, description="Never call API, use cache only (free)")
    include_posts: bool = Field(True, description="Include per-post list in response")

    @field_validator("usernames")
    @classmethod
    def _norm(cls, v: list[str]) -> list[str]:
        seen: list[str] = []
        for raw in v:
            u = normalize_username(raw)
            if u not in seen:
                seen.append(u)
        return seen


# ---------------- response ----------------
class ProfileOut(BaseModel):
    user_id: Optional[str] = None
    username: Optional[str] = None
    name: Optional[str] = None
    bio: Optional[str] = None
    location: Optional[str] = None
    website: Optional[str] = None
    profile_url: Optional[str] = None
    profile_picture: Optional[str] = None
    banner: Optional[str] = None
    followers: Optional[int] = None
    following: Optional[int] = None
    posts_count: Optional[int] = None
    likes_given_count: Optional[int] = None
    media_count: Optional[int] = None
    created_at: Optional[str] = None
    verified_blue: Optional[bool] = None
    verified_type: Optional[str] = None
    protected: Optional[bool] = None
    unavailable: Optional[bool] = None
    unavailable_reason: Optional[str] = None
    pinned_tweet_ids: list[str] = []
    username_changes: Optional[int] = None
    account_based_in: Optional[str] = None


class PostOut(BaseModel):
    id: str
    url: Optional[str] = None
    text: str = ""
    created_at: Optional[str] = None
    kind: Literal["original", "reply", "retweet", "quote"]
    in_reply_to_username: Optional[str] = None
    like_count: int = 0
    retweet_count: int = 0
    reply_count: int = 0
    quote_count: int = 0
    view_count: int = 0
    replies_collected: Optional[int] = None  # None = not fetched
    retweeters_collected: Optional[int] = None


class AccountOut(BaseModel):
    profile: ProfileOut
    posts_analyzed: int
    timeline_exhausted: bool
    posts: list[PostOut] = []


class InteractionEvent(BaseModel):
    type: InteractionType
    actor: str  # who did it
    target: str  # who received it  (arrow: actor -> target)
    post_id: Optional[str] = None  # post the interaction happened on
    post_url: Optional[str] = None
    comment_id: Optional[str] = None  # the reply/quote/retweet tweet itself
    comment_url: Optional[str] = None
    text: str = ""
    created_at: Optional[str] = None
    source: str = ""


class EdgeStats(BaseModel):
    replies: int = 0
    retweets: int = 0
    quotes: int = 0
    mentions: int = 0
    total: int = 0
    weighted_score: int = 0
    post_ids: list[str] = []
    evidence: list[InteractionEvent] = []


class SuspectLink(BaseModel):
    a: str
    b: str
    total_interactions: int
    weighted_score: int
    shared_post_ids: list[str]
    a_to_b: Optional[EdgeStats] = None  # arrow a -> b
    b_to_a: Optional[EdgeStats] = None  # arrow b -> a


class Interactor(BaseModel):
    username: str
    user_id: Optional[str] = None
    name: Optional[str] = None
    profile_picture: Optional[str] = None
    total_interactions: int
    weighted_score: int
    replies: int
    retweets: int
    quotes: int
    mentions: int
    inbound: Optional[EdgeStats] = None  # interactor -> suspect
    outbound: Optional[EdgeStats] = None  # suspect -> interactor


class CommonInteractor(BaseModel):
    username: str
    user_id: Optional[str] = None
    name: Optional[str] = None
    connected_suspects: list[str]
    total_interactions: int
    weighted_score: int


class GraphNode(BaseModel):
    id: str
    label: Optional[str] = None
    user_id: Optional[str] = None
    profile_picture: Optional[str] = None
    is_suspect: bool = False


class GraphEdge(BaseModel):
    source: str  # arrow source = actor
    target: str
    replies: int = 0
    retweets: int = 0
    quotes: int = 0
    mentions: int = 0
    total: int = 0
    weighted_score: int = 0


class Graph(BaseModel):
    nodes: list[GraphNode]
    edges: list[GraphEdge]


class Meta(BaseModel):
    generated_at: str
    usernames: list[str]
    posts_limit: int
    top_n: int
    fetch_replies: bool
    fetch_retweeters: bool
    options: dict[str, Any] = {}
    served_from_cache: dict[str, bool]
    api_requests_this_run: int
    official_x_requests_this_run: int = 0
    estimated_credits_this_run: int
    events_total: int
    weights: dict[str, int]
    warnings: list[str] = []
    limitations: list[str] = []


class AnalysisResult(BaseModel):
    accounts: dict[str, AccountOut]
    suspect_links: list[SuspectLink]
    top_interactors: dict[str, list[Interactor]]
    common_interactors: list[CommonInteractor]
    graph: Graph
    meta: Meta


class JobStatus(BaseModel):
    job_id: str
    status: Literal["queued", "running", "completed", "failed"]
    progress: list[str] = []
    created_at: str
    started_at: Optional[str] = None
    finished_at: Optional[str] = None
    error: Optional[str] = None
    result: Optional[AnalysisResult] = None
