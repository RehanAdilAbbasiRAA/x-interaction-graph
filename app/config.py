from functools import lru_cache

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """All config comes from .env / environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    # --- twitterapi.io (tweets, replies, retweeters, quotes) ---
    TWITTERAPI_IO_API_KEY: str = Field(
        "",
        validation_alias=AliasChoices(
            "TWITTERAPI_IO_API_KEY",
            "TWITTERAPI_IO_KEY",
            "TWITTERAPI_API_KEY",
            "TWITTERAPI_KEY",
        ),
    )
    TWITTERAPI_BASE_URL: str = "https://api.twitterapi.io"

    # --- official X API (profiles only: bio, counts, picture) ---
    # Give a bearer token, OR key + secret (bearer is then fetched automatically).
    X_BEARER_TOKEN: str = Field(
        "", validation_alias=AliasChoices("X_BEARER_TOKEN", "TWITTER_BEARER_TOKEN")
    )
    X_API_KEY: str = Field(
        "",
        validation_alias=AliasChoices(
            "X_API_KEY", "X_CONSUMER_KEY", "TWITTER_API_KEY", "TWITTER_CONSUMER_KEY"
        ),
    )
    X_API_SECRET: str = Field(
        "",
        validation_alias=AliasChoices(
            "X_API_SECRET",
            "X_API_KEY_SECRET",
            "X_CONSUMER_SECRET",
            "TWITTER_API_SECRET",
            "TWITTER_API_KEY_SECRET",
            "TWITTER_CONSUMER_SECRET",
        ),
    )
    X_API_BASE_URL: str = "https://api.x.com"
    USE_X_API_FOR_PROFILES: bool = True  # false = profiles via twitterapi.io only

    # --- MongoDB ---
    MONGO_URI: str = Field(
        "mongodb://localhost:27017", validation_alias=AliasChoices("MONGO_URI", "MONGODB_URI")
    )
    MONGO_DB: str = "x_interaction_graph"

    # --- rate limit: min seconds between ANY two twitterapi.io requests ---
    REQUEST_INTERVAL_SECONDS: float = 5.5
    HTTP_TIMEOUT_SECONDS: float = 30.0
    MAX_RETRIES: int = 3

    # --- scrape limits (request fields override defaults, never the MAX_*) ---
    DEFAULT_POSTS_LIMIT: int = 50
    MAX_POSTS_LIMIT: int = 1000
    MAX_USERS_PER_REQUEST: int = 50
    DEFAULT_TOP_N: int = 5
    MAX_TOP_N: int = 50
    FETCH_ABOUT: bool = False  # username-change count + country (paid twitterapi.io call)

    REPLIES_PAGE_SIZE: int = 20  # replies/v2 returns up to 20 per page
    REPLIES_QUERY_TYPE: str = "Latest"  # Relevance | Latest | Likes
    DEFAULT_REPLIES_PER_POST: int = 60
    MAX_REPLIES_PER_POST: int = 500
    DEFAULT_RETWEETER_PAGES: int = 2  # ~100 retweeters per page
    MAX_RETWEETER_PAGES: int = 10
    QUOTES_PAGE_SIZE: int = 20  # quotes returns exactly 20 per page
    DEFAULT_QUOTES_PER_POST: int = 20
    MAX_QUOTES_PER_POST: int = 200
    MAX_EVIDENCE_PER_EDGE: int = 20

    # --- credits guard: 0 = off. Counted per UTC day in MongoDB. ---
    DAILY_CREDIT_BUDGET: int = 0

    # --- cache ---
    CACHE_TTL_HOURS: float = 0  # 0 = never expire

    CORS_ORIGINS: str = "http://localhost:5173,http://127.0.0.1:5173"
    LOG_LEVEL: str = "INFO"


@lru_cache
def get_settings() -> Settings:
    return Settings()
