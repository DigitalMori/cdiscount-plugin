"""Sync cursor and last result of the Cdiscount order import (the plugin owns its table)."""

from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, Text

from app.core.utils import utc_now
from app.db.base import Base


class CdiscountSyncStateORM(Base):
    __tablename__ = "cdiscount_sync_state"

    id = Column(Integer, primary_key=True, autoincrement=True)
    cursor = Column(String(40), nullable=True)           # ISO timestamp: orders updated after it are fetched next
    last_run_at = Column(DateTime, nullable=True)
    last_imported = Column(Integer, nullable=False, default=0)
    last_duplicates = Column(Integer, nullable=False, default=0)
    last_skipped = Column(Integer, nullable=False, default=0)
    last_unmatched = Column(Text, nullable=True)         # JSON: {order reference: [skus]}
    last_failed = Column(Text, nullable=True)            # JSON: {order reference: reason}
    last_error = Column(String(300), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)


class CdiscountShipmentORM(Base):
    """A shipment already confirmed to Cdiscount, so an order is never confirmed twice automatically."""

    __tablename__ = "cdiscount_shipments"

    id = Column(Integer, primary_key=True, autoincrement=True)
    order_id = Column(Integer, ForeignKey("orders.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    carrier = Column(String(80), nullable=True)
    tracking_number = Column(String(120), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)
