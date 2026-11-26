"""Official X API v2 client. Used ONLY for profiles (bio, counts, picture) so twitterapi.io credits are kept for tweets."""
import base64
import logging
from typing import Optional

import httpx

from app.config import Settings
from app.utils.helpers import build_profile_from_x

log = logging.getLogger(__name__)

USER_FIELDS = (
    "created_at,description,entities,id,location,name,pinned_tweet_id,"
    "profile_image_url,protected,public_metrics,url,username,verified,verified_type"
)


class XAPIError(Exception):
    def __init__(self, status_code: int, message: str):
        super().__init__(f"[{status_code}] {message}")
        self.status_code = status_code
        self.message = message


class XUserNotFound(XAPIError):
    pass


class XAPIClient:
    def __init__(self, settings: Settings):
        self.s = settings
        self._bearer: str = settings.X_BEARER_TOKEN or ""
        self._http = httpx.AsyncClient(
            base_url=settings.X_API_BASE_URL, timeout=settings.HTTP_TIMEOUT_SECONDS
        )
        self.stats = {"requests": 0}

    @property
    def configured(self) -> bool:
        s = self.s
        return bool(s.USE_X_API_FOR_PROFILES and (self._bearer or (s.X_API_KEY and s.X_API_SECRET)))

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _token(self) -> str:
        if self._bearer:
            return self._bearer
        raw = f"{self.s.X_API_KEY}:{self.s.X_API_SECRET}".encode()
        try:
            r = await self._http.post(
                "/oauth2/token",
                headers={
                    "Authorization": "Basic " + base64.b64encode(raw).decode(),
                    "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
                },
                data={"grant_type": "client_credentials"},
            )
        except httpx.TransportError as exc:
            raise XAPIError(0, f"network error: {exc!r}") from exc
        if r.status_code != 200:
            raise XAPIError(r.status_code, f"bearer token request failed: {r.text[:200]}")
        tok: Optional[str] = r.json().get("access_token")
        if not tok:
            raise XAPIError(r.status_code, "bearer token missing in response")
        self._bearer = tok
        return tok

    async def get_profile(self, username: str) -> dict:
        token = await self._token()
        try:
            r = await self._http.get(
                f"/2/users/by/username/{username}",
                params={"user.fields": USER_FIELDS},
                headers={"Authorization": f"Bearer {token}"},
            )
        except httpx.TransportError as exc:
            raise XAPIError(0, f"network error: {exc!r}") from exc
        self.stats["requests"] += 1
        if r.status_code >= 400:
            raise XAPIError(r.status_code, r.text[:300])
        body = r.json()
        data = body.get("data")
        if not data:
            errs = body.get("errors") or []
            detail = "; ".join((e.get("detail") or e.get("title") or "") for e in errs) or "no data"
            raise XUserNotFound(404, detail)
        return build_profile_from_x(data)
