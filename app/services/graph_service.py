"""Turn cached posts/replies/retweeters into directed interaction events and aggregate them.

Arrow = actor -> target.
  reply   : actor replied to target (comment on target's post)
  retweet : actor retweeted target's post
  quote   : actor quote-tweeted target's post
  mention : actor tagged target in a post

Likes: twitterapi.io has no "who liked tweet" endpoint, so likes are NOT in the graph.
"""
from typing import Any, Optional

from app.config import Settings
from app.schemas.models import (
    AccountOut,
    AnalysisResult,
    CommonInteractor,
    EdgeStats,
    Graph,
    GraphEdge,
    GraphNode,
    InteractionEvent,
    Interactor,
    Meta,
    PostOut,
    ProfileOut,
    SuspectLink,
)
from app.utils.helpers import now_iso

WEIGHTS = {"reply": 3, "quote": 3, "retweet": 2, "mention": 1}
FIELD = {"reply": "replies", "retweet": "retweets", "quote": "quotes", "mention": "mentions"}
LIMITATIONS = [
    "Likes are not included: twitterapi.io has no endpoint listing users who liked a post (only like counts).",
    "Replies/retweeters/quotes per post are capped by replies_per_post / retweeter_pages / quotes_per_post (raise them: only missing pages are fetched).",
    "Interactions are limited to the scraped post window (posts_limit) plus replies found under those posts.",
]


def _lc(v: Optional[str]) -> str:
    return (v or "").lower()


def _ev(type_: str, actor: str, target: str, post_id: Optional[str], comment_id: Optional[str],
        text: str, created_at: Optional[str], comment_url: Optional[str], source: str) -> dict:
    return {
        "type": type_,
        "actor": actor,
        "target": target,
        "post_id": post_id,
        "post_url": f"https://x.com/i/status/{post_id}" if post_id else None,
        "comment_id": comment_id,
        "comment_url": comment_url or (f"https://x.com/i/status/{comment_id}" if comment_id else None),
        "text": (text or "")[:500],
        "created_at": created_at,
        "source": source,
    }


def extract_events(entry: dict, limit: int) -> tuple[list[dict], dict[str, dict]]:
    me = entry["username"].lower()
    events: list[dict] = []
    users: dict[str, dict] = {}

    def see(u: Optional[dict]) -> None:
        if not u or not u.get("userName"):
            return
        cur = users.setdefault(u["userName"].lower(), {})
        for k, v in u.items():
            if v and not cur.get(k):
                cur[k] = v

    posts = entry["posts"][:limit]

    # 1) what the suspect did (own timeline)
    for t in posts:
        see(t["author"])
        rt, qt = t.get("retweeted"), t.get("quoted")
        reply_to = _lc(t.get("inReplyToUsername")) or None
        if reply_to:
            see({"id": t.get("inReplyToUserId"), "userName": t.get("inReplyToUsername")})

        if rt:
            a = rt["author"]
            see(a)
            tgt = _lc(a.get("userName"))
            if tgt and tgt != me:
                events.append(_ev("retweet", me, tgt, rt["id"], t["id"], "", t["createdAt"], t.get("url"), "timeline"))
            continue
        if t["isReply"] and reply_to and reply_to != me:
            events.append(_ev("reply", me, reply_to, t.get("inReplyToId"), t["id"], t["text"], t["createdAt"], t.get("url"), "timeline"))
        if qt:
            a = qt["author"]
            see(a)
            tgt = _lc(a.get("userName"))
            if tgt and tgt != me:
                events.append(_ev("quote", me, tgt, qt["id"], t["id"], t["text"], t["createdAt"], t.get("url"), "timeline"))
        for m in t.get("mentions", []):
            mu = _lc(m.get("userName"))
            if mu and mu != me and mu != reply_to:
                see(m)
                events.append(_ev("mention", me, mu, t["id"], t["id"], t["text"], t["createdAt"], t.get("url"), "timeline"))

    # 2) what others did on the suspect's posts
    for t in posts:
        e = entry["enrichment"].get(t["id"])
        if not e:
            continue
        for r in e.get("replies", []):
            a = r["author"]
            actor = _lc(a.get("userName"))
            if not actor or actor == me:
                continue
            see(a)
            target = _lc(r.get("inReplyToUsername")) or me
            events.append(_ev("reply", actor, target, t["id"], r["id"], r["text"], r["createdAt"], r.get("url"), "replies"))
        for u in e.get("retweeters", []):
            actor = _lc(u.get("userName"))
            if not actor or actor == me:
                continue
            see(u)
            events.append(_ev("retweet", actor, me, t["id"], None, "", None, None, "retweeters"))
        for q in e.get("quotes", []):
            a = q["author"]
            actor = _lc(a.get("userName"))
            if not actor or actor == me:
                continue
            see(a)
            events.append(_ev("quote", actor, me, t["id"], q["id"], q["text"], q["createdAt"], q.get("url"), "quotes"))
    return events, users


def _dedupe(events: list[dict]) -> list[dict]:
    seen: dict[tuple, dict] = {}
    for e in events:
        if e["type"] == "retweet":
            key = ("retweet", e["actor"], e["target"], e["post_id"])
        else:
            key = (e["type"], e["comment_id"], e["target"])
        cur = seen.get(key)
        if cur is None:
            seen[key] = e
        elif not cur.get("created_at") and e.get("created_at"):
            seen[key] = e
    return sorted(seen.values(), key=lambda x: x.get("created_at") or "", reverse=True)


def _aggregate(events: list[dict], cap: int) -> dict[tuple[str, str], dict]:
    edges: dict[tuple[str, str], dict] = {}
    for e in events:
        raw = edges.setdefault(
            (e["actor"], e["target"]),
            {"replies": 0, "retweets": 0, "quotes": 0, "mentions": 0, "total": 0,
             "weighted_score": 0, "_posts": set(), "evidence": []},
        )
        raw[FIELD[e["type"]]] += 1
        raw["total"] += 1
        raw["weighted_score"] += WEIGHTS[e["type"]]
        if e["post_id"]:
            raw["_posts"].add(e["post_id"])
        if len(raw["evidence"]) < cap:
            raw["evidence"].append(e)
    return edges


def _stats(raw: Optional[dict], with_evidence: bool = True) -> Optional[EdgeStats]:
    if not raw:
        return None
    return EdgeStats(
        replies=raw["replies"], retweets=raw["retweets"], quotes=raw["quotes"],
        mentions=raw["mentions"], total=raw["total"], weighted_score=raw["weighted_score"],
        post_ids=sorted(raw["_posts"]),
        evidence=[InteractionEvent(**e) for e in raw["evidence"]] if with_evidence else [],
    )


def _kind(t: dict) -> str:
    if t.get("retweeted"):
        return "retweet"
    if t.get("isReply"):
        return "reply"
    if t.get("quoted"):
        return "quote"
    return "original"


def build_analysis(
    entries: dict[str, dict],
    *,
    posts_limit: int,
    top_n: int,
    fetch_replies: bool,
    fetch_retweeters: bool,
    include_posts: bool,
    served_from_cache: dict[str, bool],
    api_requests: int,
    credits: int,
    settings: Settings,
    options: Optional[dict] = None,
    official_requests: int = 0,
) -> AnalysisResult:
    suspects = list(entries.keys())
    sset = set(suspects)

    all_events: list[dict] = []
    users: dict[str, dict] = {}
    for entry in entries.values():
        ev, seen = extract_events(entry, posts_limit)
        all_events += ev
        for k, v in seen.items():
            cur = users.setdefault(k, {})
            for kk, vv in v.items():
                if vv and not cur.get(kk):
                    cur[kk] = vv
    events = _dedupe(all_events)
    edges = _aggregate(events, settings.MAX_EVIDENCE_PER_EDGE)

    # ----- accounts -----
    accounts: dict[str, AccountOut] = {}
    warnings: list[str] = []
    for u, entry in entries.items():
        posts_out: list[PostOut] = []
        window = entry["posts"][:posts_limit]
        if include_posts:
            for t in window:
                e = entry["enrichment"].get(t["id"], {})
                posts_out.append(PostOut(
                    id=t["id"], url=t.get("url"), text=t["text"], created_at=t["createdAt"],
                    kind=_kind(t), in_reply_to_username=t.get("inReplyToUsername"),
                    like_count=t["likeCount"], retweet_count=t["retweetCount"],
                    reply_count=t["replyCount"], quote_count=t["quoteCount"], view_count=t["viewCount"],
                    replies_collected=len(e["replies"]) if e.get("replies_done") else None,
                    retweeters_collected=len(e["retweeters"]) if e.get("retweeters_done") else None,
                ))
        accounts[u] = AccountOut(
            profile=ProfileOut(**(entry["profile"] or {})),
            posts_analyzed=len(window),
            timeline_exhausted=bool(entry["timeline"]["exhausted"]),
            posts=posts_out,
        )
        warnings += entry.get("warnings", [])
        for kind in ("replies", "retweeters", "quotes"):
            if any(v.get(f"{kind}_truncated") for v in entry["enrichment"].values()):
                warnings.append(f"@{u}: some posts have more {kind} than the current limit fetched (raise it: only the gap is fetched)")

    # ----- suspect <-> suspect -----
    links: list[SuspectLink] = []
    for i, a in enumerate(suspects):
        for b in suspects[i + 1:]:
            ab, ba = edges.get((a, b)), edges.get((b, a))
            posts = set(ab["_posts"] if ab else []) | set(ba["_posts"] if ba else [])
            links.append(SuspectLink(
                a=a, b=b,
                total_interactions=(ab["total"] if ab else 0) + (ba["total"] if ba else 0),
                weighted_score=(ab["weighted_score"] if ab else 0) + (ba["weighted_score"] if ba else 0),
                shared_post_ids=sorted(posts),
                a_to_b=_stats(ab), b_to_a=_stats(ba),
            ))
    links.sort(key=lambda l: l.weighted_score, reverse=True)

    # ----- top interactors per suspect -----
    def info(name: str) -> dict:
        return users.get(name, {})

    top: dict[str, list[Interactor]] = {}
    per_other: dict[str, dict[str, int]] = {}  # other -> {suspect: total}
    other_scores: dict[str, int] = {}
    for s in suspects:
        others: dict[str, dict[str, Any]] = {}
        for (act, tgt), raw in edges.items():
            if tgt == s and act not in sset:
                others.setdefault(act, {})["in"] = raw
            elif act == s and tgt not in sset:
                others.setdefault(tgt, {})["out"] = raw
        rows = []
        for name, d in others.items():
            i_, o_ = d.get("in"), d.get("out")
            tot = lambda k: (i_[k] if i_ else 0) + (o_[k] if o_ else 0)  # noqa: E731
            row = Interactor(
                username=name, user_id=info(name).get("id"), name=info(name).get("name"),
                profile_picture=info(name).get("profilePicture"),
                total_interactions=tot("total"), weighted_score=tot("weighted_score"),
                replies=tot("replies"), retweets=tot("retweets"), quotes=tot("quotes"), mentions=tot("mentions"),
                inbound=_stats(i_), outbound=_stats(o_),
            )
            rows.append(row)
            per_other.setdefault(name, {})[s] = row.total_interactions
            other_scores[name] = other_scores.get(name, 0) + row.weighted_score
        rows.sort(key=lambda r: (r.weighted_score, r.total_interactions, r.username), reverse=True)
        top[s] = rows[:top_n]

    common = [
        CommonInteractor(
            username=n, user_id=info(n).get("id"), name=info(n).get("name"),
            connected_suspects=sorted(m), total_interactions=sum(m.values()),
            weighted_score=other_scores[n],
        )
        for n, m in per_other.items() if len(m) >= 2
    ]
    common.sort(key=lambda c: (c.weighted_score, c.total_interactions), reverse=True)
    common = common[: max(top_n, 10)]

    # ----- graph (suspects + top interactors + common) -----
    ids = list(suspects)
    for rows in top.values():
        ids += [r.username for r in rows]
    ids += [c.username for c in common]
    ids = list(dict.fromkeys(ids))
    idset = set(ids)
    nodes = []
    for n in ids:
        prof = accounts[n].profile if n in accounts else None
        nodes.append(GraphNode(
            id=n,
            label=(prof.name if prof else info(n).get("name")) or n,
            user_id=(prof.user_id if prof else info(n).get("id")),
            profile_picture=(prof.profile_picture if prof else info(n).get("profilePicture")),
            is_suspect=n in sset,
        ))
    g_edges = [
        GraphEdge(source=a, target=t, replies=r["replies"], retweets=r["retweets"], quotes=r["quotes"],
                  mentions=r["mentions"], total=r["total"], weighted_score=r["weighted_score"])
        for (a, t), r in edges.items() if a in idset and t in idset and a != t
    ]
    g_edges.sort(key=lambda e: e.weighted_score, reverse=True)

    meta = Meta(
        generated_at=now_iso(), usernames=suspects, posts_limit=posts_limit, top_n=top_n,
        fetch_replies=fetch_replies, fetch_retweeters=fetch_retweeters, options=options or {},
        served_from_cache=served_from_cache, api_requests_this_run=api_requests,
        official_x_requests_this_run=official_requests,
        estimated_credits_this_run=credits, events_total=len(events), weights=WEIGHTS,
        warnings=list(dict.fromkeys(warnings)), limitations=LIMITATIONS,
    )
    return AnalysisResult(
        accounts=accounts, suspect_links=links, top_interactors=top,
        common_interactors=common, graph=Graph(nodes=nodes, edges=g_edges), meta=meta,
    )
