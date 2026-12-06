"""Tell Cdiscount an imported order shipped (staff supplies carrier and tracking; the core stores none)."""

from typing import Any, Callable, Optional, Protocol

from app.core.exceptions import BusinessRuleViolationError, DomainValidationError, EntityNotFoundError
from app.plugins.cdiscount.mapper import SOURCE


class IShipmentChannel(Protocol):
    def confirm_shipment(self, order_id: str, carrier: str, tracking_number: str, tracking_url: str = "") -> None: ...


class ShipmentConfirmer:
    def __init__(self, channel: IShipmentChannel, find_order: Callable[[int], Optional[Any]]):
        self._channel, self._find = channel, find_order

    def confirm(self, order_id: int, carrier: str, tracking_number: str, tracking_url: str = "") -> str:
        order = self._find(order_id)
        if order is None:
            raise EntityNotFoundError("Order not found.")
        if getattr(order, "external_source", None) != SOURCE or not getattr(order, "external_reference", None):
            raise BusinessRuleViolationError("This order does not come from Cdiscount.")
        carrier, tracking_number = " ".join((carrier or "").split()), " ".join((tracking_number or "").split())
        if not carrier or not tracking_number or len(carrier) > 80 or len(tracking_number) > 120:
            raise DomainValidationError("Carrier and tracking number are required.")
        self._channel.confirm_shipment(order.external_reference, carrier, tracking_number, (tracking_url or "").strip())
        return order.external_reference
