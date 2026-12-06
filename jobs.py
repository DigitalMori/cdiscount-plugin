"""The scheduled import: one run reads the store settings, imports new orders and records the outcome."""

import logging

from app.core.background import PeriodicJob
from app.db.session import SessionLocal
from app.plugins.cdiscount.client import CdiscountClient
from app.plugins.cdiscount.config import CdiscountConfig
from app.plugins.cdiscount.router import build_import_service
from app.repositories.settings import SettingsRepository

logger = logging.getLogger(__name__)

IMPORT_INTERVAL_SECONDS = 600.0


def run_import() -> None:
    with SessionLocal() as db:
        store = SettingsRepository(db).get_settings(1)
        config = CdiscountConfig.from_settings(getattr(store, "extra_settings", None) or {})
        if not config.configured:
            return
        report = build_import_service(db, CdiscountClient(config)).run()
        logger.info("Cdiscount import: %s new, %s unmatched, %s failed", report.imported, len(report.unmatched), len(report.failed))


def import_job() -> PeriodicJob:
    return PeriodicJob(name="import-orders", run=run_import, interval_seconds=IMPORT_INTERVAL_SECONDS, first_delay_seconds=60.0)
