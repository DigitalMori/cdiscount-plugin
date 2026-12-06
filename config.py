"""Plugin configuration read from the store ``extra_settings`` (SRP: parsing only, no I/O)."""

from dataclasses import dataclass
from typing import Any, Mapping

from app.core.security import decrypt_field

CLIENT_ID_KEY = "cdiscount_client_id"
CLIENT_SECRET_KEY = "cdiscount_client_secret"  # "secret" in the name: stored encrypted
SELLER_ID_KEY = "cdiscount_seller_id"
MARKETPLACE_KEY = "cdiscount_marketplace"
SANDBOX_KEY = "cdiscount_sandbox"

DEFAULT_MARKETPLACE = "CDISCOUNT"
MARKETPLACES = ("CDISCOUNT",)

AUTH_URLS = {
    False: "https://auth.octopia-io.net/auth/realms/maas-prod/protocol/openid-connect/token",
    True: "https://auth.octopia-io.net/auth/realms/maas-sandbox/protocol/openid-connect/token",
}
API_BASES = {False: "https://api.octopia-io.net/seller/v2", True: "https://api.sandbox.octopia-io.net/seller/v2"}


def _text(value: Any) -> str:
    return " ".join(str(value or "").split())


@dataclass(frozen=True)
class CdiscountConfig:
    client_id: str = ""
    client_secret: str = ""
    seller_id: str = ""
    marketplace: str = DEFAULT_MARKETPLACE
    sandbox: bool = False

    @property
    def configured(self) -> bool:
        return bool(self.client_id and self.client_secret and self.seller_id)

    @property
    def token_url(self) -> str:
        return AUTH_URLS[self.sandbox]

    @property
    def api_base(self) -> str:
        return API_BASES[self.sandbox]

    @classmethod
    def from_settings(cls, extra: Mapping[str, Any]) -> "CdiscountConfig":
        marketplace = _text(extra.get(MARKETPLACE_KEY)).upper()
        return cls(
            client_id=_text(extra.get(CLIENT_ID_KEY)),
            client_secret=(decrypt_field(extra.get(CLIENT_SECRET_KEY, "")) or "").strip(),
            seller_id=_text(extra.get(SELLER_ID_KEY)),
            marketplace=marketplace if marketplace in MARKETPLACES else DEFAULT_MARKETPLACE,
            sandbox=extra.get(SANDBOX_KEY) in (True, "true", "True", "1", 1),
        )
