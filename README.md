# X Interaction Graph

FastAPI service. Give it X usernames (2 now, up to 50). It pulls data from **twitterapi.io**,
caches everything in MongoDB, and returns who interacts with whom (reply / retweet / quote / mention),
with direction arrows, evidence, and top interactors.

## Setup

```bash
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements.txt
# create .env in project root (see below)
uvicorn app.main:app --reload --reload-dir app
```
`--reload-dir app` matters: otherwise cache writes in `data/` restart the server.

Docs UI: http://127.0.0.1:8000/docs

## .env

```
TWITTERAPI_IO_API_KEY=...        # tweets / replies / retweeters / quotes
X_BEARER_TOKEN=...               # official X API, profiles only (or X_API_KEY + X_API_SECRET)
MONGO_URI=mongodb://localhost:27017
MONGO_DB=x_interaction_graph
```
See `.env.example`. Profiles (bio, followers, picture) come from the official X API; twitterapi.io
is only a fallback if X credentials are missing or fail. Collections are created on startup.

Limits (defaults): `DEFAULT_POSTS_LIMIT=50`, `DEFAULT_REPLIES_PER_POST=60` (20/page),
`DEFAULT_RETWEETER_PAGES=2`, `MAX_TOP_N=50`, `DAILY_CREDIT_BUDGET=0` (off), `FETCH_ABOUT=false`,
`REQUEST_INTERVAL_SECONDS=5.5` (lower it on a paid plan).

## Run

```bash
pip install -r requirements.txt
uvicorn app.main:app --reload --reload-dir app        # API  http://127.0.0.1:8000/docs
cd frontend && npm install && npm run dev               # UI   http://localhost:5173
# or: npm run build  -> UI served by the backend at http://127.0.0.1:8000/
```

## API

`POST /api/v1/analysis` (async job, poll `GET /api/v1/analysis/{id}`), `POST /api/v1/plan` (cost estimate, free),
`GET /api/v1/cache`, `DELETE /api/v1/cache/{username}`, `GET /api/v1/usage`.
Request fields: `usernames, posts_limit, replies_per_post, retweeter_pages, fetch_quotes, quotes_per_post,
top_n, fetch_replies, fetch_retweeters, force_refresh, cache_only`.

## Cache (MongoDB)

Collections: `profiles, posts, replies, retweeters, quotes, fetch_state, usage`.
Every API page is saved with its cursor. Same limits again = 0 calls. Raise replies 60 -> 120 = only pages 4-6
are fetched. `top_n` never costs credits. `cache_only` never calls any API. A failed call is stored and not retried
(no repeat spend); use `force_refresh` or delete the user's cache to retry.

## Endpoints used (twitterapi.io)

user timeline `/twitter/user/last_tweets`, replies `/twitter/tweet/replies/v2` (Latest), retweeters, quotes
`/twitter/tweet/quotes` (opt-in). Thread context client method exists but is unused (needs a tweet id, page size varies).
Likes: no endpoint lists who liked a tweet.

## Test (0 credits, no mongod)

```bash
pip install -r requirements-dev.txt && python tests/smoke_test.py
python tests/demo_server.py      # fake data + in-memory Mongo, UI at :8000 after npm run build
```
