from typing import Optional

from sqlalchemy.orm import Session

from app.plugins.cdiscount.models import CdiscountShipmentORM, CdiscountSyncStateORM


class CdiscountSyncStateRepository:
    def __init__(self, db: Session):
        self.db = db

    def get(self) -> Optional[CdiscountSyncStateORM]:
        return self.db.query(CdiscountSyncStateORM).order_by(CdiscountSyncStateORM.id).first()

    def get_or_create(self) -> CdiscountSyncStateORM:
        state = self.get()
        if state is None:
            state = CdiscountSyncStateORM()
            self.db.add(state)
            self.db.flush()
        return state

    def commit(self) -> None:
        self.db.commit()


class CdiscountShipmentRepository:
    def __init__(self, db: Session):
        self.db = db

    def for_order(self, order_id: int) -> Optional[CdiscountShipmentORM]:
        return self.db.query(CdiscountShipmentORM).filter(CdiscountShipmentORM.order_id == order_id).first()

    def record(self, order_id: int, carrier: str, tracking_number: str) -> CdiscountShipmentORM:
        row = self.for_order(order_id) or CdiscountShipmentORM(order_id=order_id)
        row.carrier, row.tracking_number = carrier[:80], tracking_number[:120]
        self.db.add(row)
        self.db.commit()
        return row
