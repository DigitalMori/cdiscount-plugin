"""Cdiscount order JSON -> core ``ExternalOrder`` (pure: no I/O)."""

from typing import Any, Dict, Mapping, Optional

from app.services.marketplace import ExternalBuyer, ExternalLine, ExternalOrder

SOURCE = "cdiscount"
SKIPPED_STATES = frozenset({
    "cancelled", "canceled", "refused", "refusedbyseller", "refunded", "unpaid", "waitingforpayment", "paymentpending",
    "paymentfailed", "expired", "waitingforacceptation", "pending",
})


class SkippedOrder(Exception):
    """The order must not be imported (yet): cancelled, unpaid or not accepted."""


class InvalidChannelOrder(ValueError):
    """The order lacks data the core needs."""


def _s(value: Any) -> str:
    return " ".join(str(value if value is not None else "").split())


def _pick(data: Mapping[str, Any], *keys: str) -> Any:
    for key in keys:
        if data.get(key) not in (None, ""):
            return data[key]
    return None


def _amount(value: Any) -> float:
    if isinstance(value, Mapping):
        value = _pick(value, "amount", "value", "priceIncludingVat")
    try:
        return round(float(value if value is not None else 0), 2)
    except (TypeError, ValueError):
        raise InvalidChannelOrder("Invalid amount in the Cdiscount order.")


def order_state(raw: Mapping[str, Any]) -> str:
    return _s(_pick(raw, "status", "orderStatus", "state")).replace("_", "").replace(" ", "").lower()


def order_reference(raw: Mapping[str, Any]) -> str:
    return _s(_pick(raw, "orderId", "id", "orderNumber"))


def order_timestamp(raw: Mapping[str, Any]) -> Optional[str]:
    value = _pick(raw, "updatedAt", "lastUpdatedAt", "createdAt", "orderDate")
    return _s(value) or None


def _buyer(raw: Mapping[str, Any]) -> ExternalBuyer:
    customer: Dict[str, Any] = raw.get("customer") or {}
    addr: Dict[str, Any] = raw.get("shippingAddress") or raw.get("deliveryAddress") or {}
    name = _s(f"{_s(addr.get('firstName') or customer.get('firstName'))} {_s(addr.get('lastName') or customer.get('lastName'))}")
    company = _s(addr.get("companyName"))
    street = _s(" ".join(_s(addr.get(k)) for k in ("street", "addressLine1", "addressComplement", "addressLine2") if addr.get(k)))
    phone = _s(_pick(addr, "mobile", "phone") or _pick(customer, "mobile", "phone")) or None
    email = _s(customer.get("email")) or None
    return ExternalBuyer(
        name=name or company, address=street, city=_s(addr.get("city")), postal_code=_s(_pick(addr, "postalCode", "zipCode")),
        country=_s(_pick(addr, "countryCode", "country")).upper()[:2] or "FR", email=email, phone=phone,
    )


def map_order(raw: Mapping[str, Any], default_currency: str = "EUR") -> ExternalOrder:
    """Map one channel order; raises ``SkippedOrder`` for cancelled/unpaid states and ``InvalidChannelOrder`` for bad data."""
    reference = order_reference(raw)
    if not reference:
        raise InvalidChannelOrder("The Cdiscount order has no id.")
    state = order_state(raw)
    if state in SKIPPED_STATES:
        raise SkippedOrder(state)
    lines = []
    for item in raw.get("lines") or raw.get("orderLines") or []:
        sku = _s(_pick(item, "sellerProductId", "sku", "offerReference"))
        qty = int(_amount(_pick(item, "quantity", "orderedQuantity") or 0))
        if str(item.get("status", "")).lower() in ("cancelled", "canceled", "refused"):
            continue
        lines.append(ExternalLine(sku=sku, quantity=qty, unit_price=_amount(_pick(item, "unitPrice", "priceIncludingVat", "salePrice"))))
    if not lines:
        raise InvalidChannelOrder("The Cdiscount order has no lines.")
    shipping = _amount(_pick(raw, "shippingCost", "deliveryPrice", "shippingPrice") or 0)
    currency = _s(raw.get("currency") or default_currency).upper() or default_currency
    return ExternalOrder(SOURCE, reference, _buyer(raw), tuple(lines), shipping, currency)
