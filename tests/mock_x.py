"""Fake twitterapi.io + official X API responses shared by smoke_test and demo_server."""
import httpx

U = {n: {"id": str(i), "userName": n, "name": n.title(), "profilePicture": f"http://img/{n}"}
     for i, n in enumerate(["alice", "bob", "carol", "dave"], 1)}


def tw(id_, author, text="", **kw):
    base = {"id": id_, "url": f"https://x.com/{author}/status/{id_}", "text": text,
            "createdAt": "Tue Dec 10 07:00:30 +0000 2024", "author": U[author], "isReply": False,
            "likeCount": 1, "retweetCount": 0, "replyCount": 0, "quoteCount": 0, "viewCount": 5,
            "entities": {"user_mentions": []}}
    base.update(kw)
    return base


a1 = tw("a1", "alice", "hello", replyCount=5, retweetCount=2, quoteCount=1)
b1 = tw("b1", "bob", "bob post", replyCount=2, retweetCount=1)
TIMELINES = {
    "alice": [a1, tw("a2", "alice", "quiet"),
              tw("a3", "alice", "@bob nice", isReply=True, inReplyToId="b1", inReplyToUsername="bob",
                 inReplyToUserId="2", entities={"user_mentions": [{"id_str": "2", "screen_name": "bob"}]}),
              tw("a4", "alice", "RT", retweeted_tweet=b1)],
    "bob": [b1, tw("r_b2", "bob", "@alice yo", isReply=True, inReplyToId="a1", inReplyToUsername="alice",
                   inReplyToUserId="1")],
    "dave": [],
}
REPLIES = {
    "a1": [tw("r_b2", "bob", "@alice yo", isReply=True, inReplyToUsername="alice"),
           tw("r_c1", "carol", "c1", isReply=True, inReplyToUsername="alice"),
           tw("r_c2", "carol", "c2", isReply=True, inReplyToUsername="alice"),
           tw("r_c4", "carol", "c4", isReply=True, inReplyToUsername="alice"),
           tw("r_d1", "dave", "d1", isReply=True, inReplyToUsername="alice")],
    "b1": [tw("a3", "alice", "@bob nice", isReply=True, inReplyToUsername="bob"),
           tw("r_c3", "carol", "c3", isReply=True, inReplyToUsername="bob")],
}
RETWEETERS = {"a1": [U["dave"], U["bob"]], "b1": [U["alice"], U["dave"]]}
QUOTES = {"a1": [tw("q_c1", "carol", "quoting alice", quoted_tweet=a1)]}
CALLS: list[tuple[str, dict]] = []
PAGE = 2


def handler(req: httpx.Request) -> httpx.Response:
    p, q = req.url.path, dict(req.url.params)
    CALLS.append((p, q))
    if p == "/twitter/user/info":
        u = U[q["userName"]]
        return httpx.Response(200, json={"status": "success", "data": {**u, "description": "bio",
                              "followers": 10, "following": 5, "statusesCount": 4}})
    if p == "/twitter/user/last_tweets":
        name = [k for k, v in U.items() if v["id"] == q.get("userId")][0]
        return httpx.Response(200, json={"status": "success", "data": {"tweets": TIMELINES[name]},
                                         "has_next_page": False, "next_cursor": ""})
    if p == "/twitter/tweet/replies/v2":
        rows = REPLIES[q["tweetId"]]
        i = int(q["cursor"] or 0)
        nxt = i + PAGE
        return httpx.Response(200, json={"status": "success", "tweets": rows[i:nxt],
                                         "has_next_page": nxt < len(rows), "next_cursor": str(nxt)})
    if p == "/twitter/tweet/retweeters":
        return httpx.Response(200, json={"users": RETWEETERS[q["tweetId"]], "has_next_page": False,
                                         "next_cursor": ""})
    if p == "/twitter/tweet/quotes":
        return httpx.Response(200, json={"status": "success", "tweets": QUOTES.get(q["tweetId"], []),
                                         "has_next_page": False, "next_cursor": ""})
    return httpx.Response(404, text="nope")


def x_handler(req: httpx.Request) -> httpx.Response:
    CALLS.append((req.url.path, {}))
    assert req.headers["authorization"] == "Bearer xtoken"
    name = req.url.path.rsplit("/", 1)[1]
    if name == "dave":
        return httpx.Response(401, text="unauthorized")  # forces twitterapi.io fallback
    if name == "ghost":
        return httpx.Response(200, json={"errors": [{"title": "Not Found Error", "detail": "Could not find user"}]})
    u = U[name]
    return httpx.Response(200, json={"data": {
        "id": u["id"], "username": name, "name": u["name"], "description": f"{name} bio",
        "profile_image_url": f"https://x/{name}_normal.jpg", "created_at": "2015-01-01T00:00:00.000Z",
        "public_metrics": {"followers_count": 111, "following_count": 22, "tweet_count": 333},
        "entities": {"url": {"urls": [{"expanded_url": "https://site.example"}]}}}})
