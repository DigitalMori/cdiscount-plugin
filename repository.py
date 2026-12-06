from typing import Optional

from sqlalchemy.orm import Session

from app.plugins.cdiscount.models import CdiscountSyncStateORM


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
