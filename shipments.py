"""Tell Cdiscount an imported order shipped (staff supplies carrier and tracking; the core stores none)."""

from typing import Any, Callable, Dict, Optional, Protocol

from app.core.exceptions import BusinessRuleViolationError, DomainValidationError, EntityNotFoundError
from app.plugins.cdiscount.mapper import SOURCE


class IShipmentChannel(Protocol):
    def confirm_shipment(self, order_id: str, carrier: str, tracking_number: str, tracking_url: str = "") -> None: ...


class IShipmentLog(Protocol):
    def for_order(self, order_id: int) -> Optional[Any]: ...
    def record(self, order_id: int, carrier: str, tracking_number: str) -> Any: ...


class ShipmentConfirmer:
    def __init__(self, channel: IShipmentChannel, find_order: Callable[[int], Optional[Any]], log: Optional[IShipmentLog] = None):
        self._channel, self._find, self._log = channel, find_order, log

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
        if self._log is not None:
            self._log.record(order_id, carrier, tracking_number)
        return order.external_reference


class OrderShippedHandler:
    """Confirms a just-shipped Cdiscount order with the carrier and tracking another plugin holds for it (once per order)."""

    def __init__(self, confirmer: ShipmentConfirmer, find_order: Callable[[int], Optional[Any]], log: IShipmentLog,
                 tracking_of: Callable[[int], Optional[Dict[str, str]]]):
        self._confirmer, self._find, self._log, self._tracking_of = confirmer, find_order, log, tracking_of

    def handle(self, order_id: int) -> bool:
        """``True`` when the shipment was confirmed now; ``False`` when there is nothing to do (not Cdiscount, done, no tracking)."""
        order = self._find(order_id)
        if order is None or getattr(order, "external_source", None) != SOURCE or not getattr(order, "external_reference", None):
            return False
        if self._log.for_order(order_id) is not None:
            return False
        tracking = self._tracking_of(order_id) or {}
        if not tracking.get("tracking_code"):
            raise BusinessRuleViolationError("The order has no tracking number yet: create the shipping label first.")
        self._confirmer.confirm(order_id, tracking.get("carrier_name") or "", tracking["tracking_code"], tracking.get("tracking_url") or "")
        return True
