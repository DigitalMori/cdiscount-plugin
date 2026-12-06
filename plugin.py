from typing import Any, Dict, List, Optional

from fastapi import APIRouter
from sqlalchemy.orm import Session

from app.core.i18n import N_
from app.core.plugins import BasePlugin
from app.plugins.cdiscount.config import CLIENT_ID_KEY, CLIENT_SECRET_KEY, MARKETPLACE_KEY, SANDBOX_KEY, SELLER_ID_KEY
from app.plugins.cdiscount import runtime
from app.plugins.cdiscount.jobs import import_job
from app.plugins.cdiscount.models import CdiscountShipmentORM, CdiscountSyncStateORM
from app.plugins.cdiscount.router import MANAGE_PERMISSION, router as cdiscount_router

ADMIN_TEMPLATE = "cdiscount/templates/admin.jinja2"


class CdiscountPlugin(BasePlugin):
    """Import Cdiscount Marketplace orders into ZenShop and confirm shipments back."""

    id = "cdiscount"
    name = "Cdiscount"
    version = "1.0.0"
    description = "Import Cdiscount Marketplace orders as ZenShop orders and confirm their shipment with the tracking number."
    author = "ZenShop Team"

    def __init__(self) -> None:
        runtime.subscribe()

    def on_uninstall(self, session: Session) -> None:
        runtime.unsubscribe()

    def get_models(self) -> List[Any]:
        return [CdiscountSyncStateORM, CdiscountShipmentORM]

    def get_api_router(self) -> Optional[APIRouter]:
        return cdiscount_router

    def get_background_jobs(self) -> List[Any]:
        return [import_job()]

    def get_navigation_items(self) -> List[Dict[str, Any]]:
        return [{
            "url": "/backoffice/plugins/cdiscount/orders", "title": N_("Cdiscount orders"),
            "icon": "ti ti-shopping-cart", "active_view": "cdiscount", "permission": MANAGE_PERMISSION,
        }]

    def get_backoffice_pages(self) -> List[Dict[str, Any]]:
        return [{"slug": "orders", "template": ADMIN_TEMPLATE, "permission": MANAGE_PERMISSION, "active_view": "cdiscount"}]

    def get_extra_settings_schema(self) -> List[Dict[str, Any]]:
        return [
            {"key": CLIENT_ID_KEY, "label": N_("Cdiscount client ID"), "type": "text", "default": "",
             "description": N_("Client ID of your Cdiscount Marketplace API credentials (dev.cdiscount.com).")},
            {"key": CLIENT_SECRET_KEY, "label": N_("Cdiscount client secret"), "type": "text", "default": "",
             "description": N_("Client secret of the same credentials. Stored encrypted.")},
            {"key": SELLER_ID_KEY, "label": N_("Cdiscount seller ID"), "type": "text", "default": "",
             "description": N_("Your seller identifier on the Cdiscount Marketplace.")},
            {"key": MARKETPLACE_KEY, "label": N_("Cdiscount marketplace"), "type": "text", "default": "CDISCOUNT",
             "description": N_("Sales channel to import orders from. Leave CDISCOUNT unless Cdiscount told you otherwise.")},
            {"key": SANDBOX_KEY, "label": N_("Use the Cdiscount sandbox"), "type": "boolean", "default": False,
             "description": N_("Talk to the Cdiscount test environment instead of production.")},
        ]
