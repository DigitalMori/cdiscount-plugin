"""Minimal Cdiscount (Octopia seller API v2) client: OAuth2 client-credentials, pagination, backoff, error mapping."""

import logging
import time
from typing import Any, Callable, Dict, Iterator, List, Optional

import httpx

from app.plugins.cdiscount.config import CdiscountConfig
from app.plugins.cdiscount.errors import CdiscountAPIError, CdiscountAuthError, CdiscountNotConfiguredError, CdiscountRateLimitError

logger = logging.getLogger(__name__)

TIMEOUT_SECONDS = 20.0
PAGE_SIZE = 100
MAX_PAGES = 200
MAX_ATTEMPTS = 3
MAX_WAIT_SECONDS = 30.0
TOKEN_MARGIN_SECONDS = 60.0

# One process-wide token per credential set: a new client per request must not re-authenticate each time.
_TOKENS: Dict[tuple, tuple] = {}


class CdiscountClient:
    def __init__(
        self,
        config: CdiscountConfig,
        transport: Optional[httpx.BaseTransport] = None,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], None] = time.sleep,
        share_token: bool = True,
    ):
        self._config, self._transport, self._clock, self._sleep = config, transport, clock, sleep
        self._token: Optional[tuple] = None
        self._share = share_token

    @property
    def is_configured(self) -> bool:
        return self._config.configured

    def _token_key(self) -> tuple:
        return (self._config.token_url, self._config.client_id, self._config.client_secret)

    def _http(self) -> httpx.Client:
        return httpx.Client(timeout=TIMEOUT_SECONDS, transport=self._transport)

    def _access_token(self, force: bool = False) -> str:
        cached = self._token or (_TOKENS.get(self._token_key()) if self._share else None)
        if cached and not force and cached[1] - TOKEN_MARGIN_SECONDS > self._clock():
            return cached[0]
        try:
            with self._http() as http:
                response = http.post(self._config.token_url, data={
                    "grant_type": "client_credentials",
                    "client_id": self._config.client_id,
                    "client_secret": self._config.client_secret,
                })
        except httpx.HTTPError as exc:
            logger.warning("Cdiscount token request failed: %s", exc.__class__.__name__)
            raise CdiscountAuthError("Could not reach Cdiscount.") from exc
        if response.status_code >= 400:
            raise CdiscountAuthError("Cdiscount refused the credentials.", response.status_code)
        try:
            body = response.json()
            token, ttl = str(body["access_token"]), float(body.get("expires_in") or 300)
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise CdiscountAuthError("Invalid token response from Cdiscount.", response.status_code) from exc
        self._token = (token, self._clock() + ttl)
        if self._share:
            _TOKENS[self._token_key()] = self._token
        return token

    @staticmethod
    def _message(response: httpx.Response) -> str:
        try:
            body = response.json()
            if isinstance(body, dict):
                found = body.get("message") or body.get("error_description") or body.get("error") or body.get("title")
                if found:
                    return str(found)[:300]
        except ValueError:
            pass
        return f"Cdiscount answered {response.status_code}."

    @staticmethod
    def _retry_after(response: httpx.Response) -> float:
        try:
            return min(max(float(response.headers.get("Retry-After", "")), 0.0), MAX_WAIT_SECONDS)
        except ValueError:
            return 0.0

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        if not self.is_configured:
            raise CdiscountNotConfiguredError("Cdiscount is not configured.")
        refreshed = False
        for attempt in range(1, MAX_ATTEMPTS + 1):
            headers = {"Authorization": f"Bearer {self._access_token()}", "SellerId": self._config.seller_id, "Accept": "application/json"}
            try:
                with self._http() as http:
                    response = http.request(method, f"{self._config.api_base}{path}", headers=headers, **kwargs)
            except httpx.HTTPError as exc:
                logger.warning("Cdiscount request failed: %s", exc.__class__.__name__)
                raise CdiscountAPIError("Could not reach Cdiscount.") from exc
            code = response.status_code
            if code == 401 and not refreshed:
                refreshed = True
                self._access_token(force=True)
                continue
            if code == 429 or code >= 500:
                if attempt < MAX_ATTEMPTS:
                    self._sleep(self._retry_after(response) or min(2.0 ** attempt, MAX_WAIT_SECONDS))
                    continue
                if code == 429:
                    raise CdiscountRateLimitError("Cdiscount is throttling requests: try again later.", code, self._retry_after(response))
            if code in (401, 403):
                raise CdiscountAuthError(self._message(response), code)
            if code >= 400:
                raise CdiscountAPIError(self._message(response), code)
            if not response.content:
                return {}
            try:
                return response.json()
            except ValueError as exc:
                raise CdiscountAPIError("Invalid response from Cdiscount.", code) from exc
        raise CdiscountAPIError("Cdiscount request failed.")  # pragma: no cover

    @staticmethod
    def _items(body: Any) -> List[Dict[str, Any]]:
        if isinstance(body, dict):
            body = body.get("items") or body.get("orders") or body.get("data") or []
        return [item for item in body if isinstance(item, dict)] if isinstance(body, list) else []

    def orders_updated_since(self, since: Optional[str]) -> Iterator[Dict[str, Any]]:
        """Every order created or updated since the ISO timestamp ``since`` (all of them when ``None``), page by page."""
        for page in range(1, MAX_PAGES + 1):
            params: Dict[str, Any] = {"page": page, "pageSize": PAGE_SIZE, "channel": self._config.marketplace}
            if since:
                params["updatedAfter"] = since
            items = self._items(self._request("GET", "/orders", params=params))
            yield from items
            if len(items) < PAGE_SIZE:
                return

    def confirm_shipment(self, order_id: str, carrier: str, tracking_number: str, tracking_url: str = "") -> None:
        body = {"carrier": carrier, "trackingNumber": tracking_number}
        if tracking_url:
            body["trackingUrl"] = tracking_url
        self._request("POST", f"/orders/{order_id}/shipments", json=body)
