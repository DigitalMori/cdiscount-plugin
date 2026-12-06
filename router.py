"""HTTP adapter of the Cdiscount plugin, mounted under /api/v1/plugins/cdiscount."""

from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.collaborators import external_order_importer_for
from app.core.exceptions import BusinessRuleViolationError, DomainValidationError, EntityNotFoundError
from app.core.permissions import require_permission
from app.db.session import get_db
from app.plugins.cdiscount.client import CdiscountClient
from app.plugins.cdiscount.config import CdiscountConfig
from app.plugins.cdiscount.errors import CdiscountAPIError, CdiscountNotConfiguredError
from app.plugins.cdiscount.importer import OrderImportService, status_view
from app.plugins.cdiscount.repository import CdiscountSyncStateRepository
from app.plugins.cdiscount import runtime
from app.plugins.cdiscount.shipments import ShipmentConfirmer
from app.repositories.settings import SettingsRepository

router = APIRouter(prefix="/cdiscount", tags=["Plugin: Cdiscount"])

MANAGE_PERMISSION = "orders:manage"


class ShipmentBody(BaseModel):
    carrier: str = Field(..., max_length=80)
    tracking_number: str = Field(..., max_length=120)
    tracking_url: str = Field("", max_length=500)


def get_cdiscount_config(db: Session = Depends(get_db)) -> CdiscountConfig:
    store = SettingsRepository(db).get_settings(1)
    return CdiscountConfig.from_settings(getattr(store, "extra_settings", None) or {})


def get_cdiscount_client(config: CdiscountConfig = Depends(get_cdiscount_config)) -> CdiscountClient:
    return CdiscountClient(config)


def build_import_service(db: Session, client: CdiscountClient) -> OrderImportService:
    return OrderImportService(client, external_order_importer_for(db).import_order, CdiscountSyncStateRepository(db))


def get_import_service(db: Session = Depends(get_db), client: CdiscountClient = Depends(get_cdiscount_client)) -> OrderImportService:
    return build_import_service(db, client)


def get_shipment_confirmer(db: Session = Depends(get_db), client: CdiscountClient = Depends(get_cdiscount_client)) -> ShipmentConfirmer:
    return runtime.shipment_confirmer_for(db, client)


@router.get("/status", dependencies=[Depends(require_permission(MANAGE_PERMISSION))])
def sync_status(db: Session = Depends(get_db), config: CdiscountConfig = Depends(get_cdiscount_config)) -> Dict[str, Any]:
    return status_view(CdiscountSyncStateRepository(db).get(), config.configured)


@router.post("/import", dependencies=[Depends(require_permission(MANAGE_PERMISSION))])
def import_orders(
    config: CdiscountConfig = Depends(get_cdiscount_config),
    service: OrderImportService = Depends(get_import_service),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    if not config.configured:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="Cdiscount is not configured.")
    service.run()
    return status_view(CdiscountSyncStateRepository(db).get(), True)


@router.post("/orders/{order_id}/shipment", dependencies=[Depends(require_permission(MANAGE_PERMISSION))])
def confirm_shipment(order_id: int, body: ShipmentBody, confirmer: ShipmentConfirmer = Depends(get_shipment_confirmer)) -> Dict[str, Any]:
    try:
        reference = confirmer.confirm(order_id, body.carrier, body.tracking_number, body.tracking_url)
    except EntityNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=str(exc))
    except (BusinessRuleViolationError, CdiscountNotConfiguredError) as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=str(exc))
    except DomainValidationError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))
    except CdiscountAPIError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail=str(exc))
    return {"confirmed": True, "reference": reference}
