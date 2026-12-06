"""Composition root of the automatic shipment confirmation: the *shipped* event handler (the only place that knows the core)."""

import logging
from typing import Any, Optional

from app.core.collaborators import get_event_bus, get_plugin_manager, order_repository_for
from app.core.exceptions import BusinessRuleViolationError, DomainValidationError
from app.core.uow import SqlAlchemyUnitOfWork
from app.plugins.cdiscount.client import CdiscountClient
from app.plugins.cdiscount.config import CdiscountConfig
from app.plugins.cdiscount.errors import CdiscountAPIError
from app.plugins.cdiscount.repository import CdiscountShipmentRepository
from app.plugins.cdiscount.shipments import OrderShippedHandler, ShipmentConfirmer
from app.repositories.settings import SettingsRepository

logger = logging.getLogger(__name__)

PLUGIN_ID = "cdiscount"
STATUS_CHANGED = "order.status_changed"
SHIPPED = "shipped"


def config_of(session: Any) -> CdiscountConfig:
    store = SettingsRepository(session).get_settings(1)
    return CdiscountConfig.from_settings(getattr(store, "extra_settings", None) or {})


def shipment_confirmer_for(session: Any, client: CdiscountClient) -> ShipmentConfirmer:
    return ShipmentConfirmer(client, order_repository_for(session).get, CdiscountShipmentRepository(session))


def handler_for(session: Any, client: CdiscountClient) -> OrderShippedHandler:
    orders = order_repository_for(session)
    return OrderShippedHandler(
        shipment_confirmer_for(session, client), orders.get, CdiscountShipmentRepository(session),
        lambda order_id: get_plugin_manager().shipment_tracking(order_id, session=session),
    )


def on_status_changed(**event: Any) -> None:
    """Order moved to *shipped*: confirm carrier and tracking to Cdiscount. Never raises (the order flow must not break)."""
    if event.get("new_status") != SHIPPED:
        return
    try:
        with SqlAlchemyUnitOfWork() as uow:
            session = uow.session
            if not get_plugin_manager().is_enabled(PLUGIN_ID, session=session):
                return
            config = config_of(session)
            if config.configured:
                handler_for(session, CdiscountClient(config)).handle(int(event["order_id"]))
    except (BusinessRuleViolationError, DomainValidationError, CdiscountAPIError) as exc:
        logger.warning("Cdiscount shipment confirmation not sent: %s", exc)
    except Exception:
        logger.error("Cdiscount shipment confirmation crashed", exc_info=True)


def subscribe(bus: Optional[Any] = None) -> None:
    (bus or get_event_bus()).subscribe(STATUS_CHANGED, on_status_changed)


def unsubscribe(bus: Optional[Any] = None) -> None:
    (bus or get_event_bus()).unsubscribe(STATUS_CHANGED, on_status_changed)
