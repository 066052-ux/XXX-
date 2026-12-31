from __future__ import annotations

from threading import Lock
from time import monotonic

import httpx


class WeComAPIError(RuntimeError):
    pass


class WeComContactClient:
    """Small synchronous client for the approved WeCom customer-contact API."""

    BASE_URL = "https://qyapi.weixin.qq.com"
    _token_lock = Lock()
    _token_cache: dict[str, tuple[str, float]] = {}

    def __init__(self, corp_id: str, contact_secret: str, timeout: float = 8.0):
        if not corp_id or not contact_secret:
            raise ValueError("WeCom corp ID and customer-contact secret are required")
        self.corp_id = corp_id
        self.contact_secret = contact_secret
        self.timeout = timeout

    def _request_json(self, method: str, path: str, **kwargs) -> dict:
        try:
            with httpx.Client(base_url=self.BASE_URL, timeout=self.timeout) as client:
                response = client.request(method, path, **kwargs)
                response.raise_for_status()
                data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise WeComAPIError("WeCom API transport or JSON response failure") from exc
        if not isinstance(data, dict):
            raise WeComAPIError("WeCom API returned an invalid response")
        if data.get("errcode", 0) != 0:
            raise WeComAPIError(f"WeCom API rejected request with errcode {data.get('errcode')}")
        return data

    def access_token(self) -> str:
        cache_key = f"{self.corp_id}:{self.contact_secret}"
        now = monotonic()
        with self._token_lock:
            cached = self._token_cache.get(cache_key)
            if cached and cached[1] > now:
                return cached[0]
            data = self._request_json(
                "GET",
                "/cgi-bin/gettoken",
                params={"corpid": self.corp_id, "corpsecret": self.contact_secret},
            )
            token = data.get("access_token")
            if not isinstance(token, str) or not token:
                raise WeComAPIError("WeCom token response did not contain access_token")
            expires_in = max(300, int(data.get("expires_in", 7200)))
            self._token_cache[cache_key] = (token, now + max(60, expires_in - 300))
            return token

    def get_external_contact(self, external_user_id: str) -> dict:
        if not external_user_id or len(external_user_id) > 256:
            raise ValueError("Invalid external_user_id")
        data = self._request_json(
            "GET",
            "/cgi-bin/externalcontact/get",
            params={
                "access_token": self.access_token(),
                "external_userid": external_user_id,
            },
        )
        contact = data.get("external_contact")
        if not isinstance(contact, dict):
            raise WeComAPIError("WeCom response did not contain external_contact")
        if contact.get("external_userid") != external_user_id:
            raise WeComAPIError("WeCom returned a different external contact identifier")
        return data
