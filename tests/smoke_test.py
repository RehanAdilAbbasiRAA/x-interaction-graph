"""Offline smoke test: fake twitterapi.io + fake official X API (httpx.MockTransport) and
in-memory MongoDB (mongomock-motor). Costs 0 credits, needs no mongod.

Run:  pip install -r requirements-dev.txt && python tests/smoke_test.py
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.update(
    TWITTERAPI_IO_API_KEY="test", X_BEARER_TOKEN="xtoken", MONGO_URI="mongomock://",
    REQUEST_INTERVAL_SECONDS="0", REPLIES_PAGE_SIZE="2", LOG_LEVEL="WARNING",
)

import httpx  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

from mock_x import CALLS, U, handler, x_handler  # noqa: E402


def calls(path: str) -> list[dict]:
    return [q for p, q in CALLS if p == path]


with TestClient(app) as client:
    ctl = app.state.controller
    api = ctl.jobs.analysis.client
    x = ctl.jobs.analysis.scraper.x
    api._http = httpx.AsyncClient(base_url="https://api.twitterapi.io", transport=httpx.MockTransport(handler))
    x._http = httpx.AsyncClient(base_url="https://api.x.com", transport=httpx.MockTransport(x_handler))
    assert x.configured

    def run(**body):
        r = client.post("/api/v1/analysis?wait=true", json=body)
        assert r.status_code == 202, r.text
        return r.json()

    # ---- 1. full run: profiles from official X, replies V2, retweeters
    job = run(usernames=["@Alice", "https://x.com/bob"], posts_limit=50)
    assert job["status"] == "completed", job
    res = job["result"]
    assert not calls("/twitter/user/info"), "profile must come from official X API"
    assert len(calls("/2/users/by/username/alice")) == 1
    prof = res["accounts"]["alice"]["profile"]
    assert prof["followers"] == 111 and prof["bio"] == "alice bio" and prof["website"] == "https://site.example"
    assert prof["profile_picture"].endswith("alice_400x400.jpg")
    assert all(q.get("queryType") == "Latest" for q in calls("/twitter/tweet/replies/v2"))
    link = res["suspect_links"][0]
    assert link["a_to_b"]["replies"] == 1 and link["a_to_b"]["retweets"] == 1, link["a_to_b"]
    assert link["b_to_a"]["replies"] == 1 and link["b_to_a"]["retweets"] == 1, link["b_to_a"]
    top_a = res["top_interactors"]["alice"]
    assert top_a[0]["username"] == "carol" and top_a[0]["replies"] == 3, top_a[0]
    assert {"carol", "dave"} <= {c["username"] for c in res["common_interactors"]}
    assert res["meta"]["api_requests_this_run"] > 0 and res["meta"]["official_x_requests_this_run"] == 2
    print("run1 ok: requests", res["meta"]["api_requests_this_run"], "credits~", res["meta"]["estimated_credits_this_run"])

    # ---- 2. same request again: 0 API calls, same data from MongoDB
    n = len(CALLS)
    j2 = run(usernames=["@Alice", "https://x.com/bob"], posts_limit=50)
    assert len(CALLS) == n, "cache miss: API called again!"
    assert j2["result"]["meta"]["api_requests_this_run"] == 0 and all(j2["result"]["meta"]["served_from_cache"].values())
    plan = client.post("/api/v1/plan", json={"usernames": ["alice", "bob"], "posts_limit": 50}).json()
    assert plan["twitterapi_calls"] == 0 and plan["official_x_calls"] == 0, plan
    run(usernames=["alice", "bob"], posts_limit=1000)  # timeline exhausted -> still no calls
    assert len(CALLS) == n
    print("run2 ok: 0 API calls (Mongo cache), plan says 0")

    # ---- 3. resumable paging: 2 -> 4 -> 6 replies per post, only the gap is fetched
    assert client.delete("/api/v1/cache/alice").json()["deleted"] is True
    plan = client.post("/api/v1/plan", json={"usernames": ["alice"], "replies_per_post": 2, "fetch_retweeters": False}).json()
    assert plan["official_x_calls"] == 1 and plan["twitterapi_calls"] >= 1, plan
    base = dict(usernames=["alice"], posts_limit=50, fetch_retweeters=False)
    run(**base, replies_per_post=2)
    assert [q["cursor"] for q in calls("/twitter/tweet/replies/v2") if q["tweetId"] == "a1"][-1:] == [""]
    c0 = len(calls("/twitter/tweet/replies/v2"))
    r = run(**base, replies_per_post=4)
    new = calls("/twitter/tweet/replies/v2")[c0:]
    assert len(new) == 1 and new[0]["cursor"] == "2", new  # resumed from saved cursor
    c1 = len(calls("/twitter/tweet/replies/v2"))
    run(**base, replies_per_post=4)
    assert len(calls("/twitter/tweet/replies/v2")) == c1, "same limit must not refetch"
    r = run(**base, replies_per_post=6)
    new = calls("/twitter/tweet/replies/v2")[c1:]
    assert len(new) == 1 and new[0]["cursor"] == "4", new
    run(**base, replies_per_post=100)
    assert len(calls("/twitter/tweet/replies/v2")) == c1 + 1, "exhausted thread must not be refetched"
    post = [p for p in r["result"]["accounts"]["alice"]["posts"] if p["id"] == "a1"][0]
    assert post["replies_collected"] == 5, post
    print("paging ok: 2 -> 4 -> 6 replies, only gaps fetched, cursors resumed")

    # ---- 4. quotes (opt-in) + daily budget stops scraping but still returns cached data
    assert not calls("/twitter/tweet/quotes")
    ctl.usage.budget = 1  # already spent more than 1 credit today
    api.usage.budget = 1
    j = run(**base, fetch_quotes=True)
    assert j["status"] == "completed" and not calls("/twitter/tweet/quotes"), j["status"]
    assert any("stopped early" in w for w in j["result"]["meta"]["warnings"]), j["result"]["meta"]["warnings"]
    ctl.usage.budget = api.usage.budget = 0
    j = run(**base, fetch_quotes=True)
    assert len(calls("/twitter/tweet/quotes")) == 1
    carol = [t for t in j["result"]["top_interactors"]["alice"] if t["username"] == "carol"][0]
    assert carol["quotes"] == 1, carol
    print("quotes + budget ok")

    # ---- 5. fallback to twitterapi.io when official X fails; unknown user error
    run(usernames=["dave"], posts_limit=5)
    assert len(calls("/twitter/user/info")) == 1
    bad = client.post("/api/v1/analysis?wait=true", json={"usernames": ["ghost"]}).json()
    assert bad["status"] == "failed" and "not found" in bad["error"], bad
    usage = client.get("/api/v1/usage").json()
    assert usage["requests"] > 0 and usage["credits_estimate"] > 0
    print("fallback ok; usage today:", usage)

    cl = client.get("/api/v1/cache").json()
    print("cache list:", [(c["username"], c["posts_cached"], c["replies_cached"]) for c in cl])
    assert client.post("/api/v1/analysis", json={"usernames": ["bad name!"]}).status_code == 422
    assert client.get("/health").json() == {"status": "ok"}
print("ALL OK")
