"""Order import use case: fetch since the cursor, map, import through the core port, record the outcome (SRP)."""

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional, Protocol

from app.core.exceptions import BusinessRuleViolationError, DomainValidationError
from app.core.utils import utc_now
from app.plugins.cdiscount.errors import CdiscountAPIError
from app.plugins.cdiscount.mapper import InvalidChannelOrder, SkippedOrder, map_order, order_reference, order_timestamp
from app.services.marketplace import UnmatchedSkuError

logger = logging.getLogger(__name__)

CURSOR_OVERLAP = timedelta(minutes=5)  # imports are idempotent, so re-reading a few minutes is free insurance


class IOrderSource(Protocol):
    def orders_updated_since(self, since: Optional[str]) -> Iterable[Dict[str, Any]]: ...


@dataclass
class SyncReport:
    imported: int = 0
    duplicates: int = 0
    skipped: int = 0
    unmatched: Dict[str, List[str]] = field(default_factory=dict)
    failed: Dict[str, str] = field(default_factory=dict)
    error: Optional[str] = None


class OrderImportService:
    def __init__(
        self, source: IOrderSource, import_order: Callable[[Any], Any], state: Any,
        clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ):
        self._source, self._import, self._state, self._clock = source, import_order, state, clock

    def run(self) -> SyncReport:
        report, started = SyncReport(), self._clock()
        record = self._state.get_or_create()
        earliest_problem: Optional[str] = None
        try:
            for raw in self._source.orders_updated_since(record.cursor):
                if not self._one(raw, report):
                    earliest_problem = min(filter(None, (earliest_problem, order_timestamp(raw))), default=earliest_problem)
        except CdiscountAPIError as exc:
            report.error = str(exc)[:300]
            earliest_problem = record.cursor or earliest_problem  # keep the cursor: nothing is lost
        self._record(record, report, started, earliest_problem)
        return report

    def _one(self, raw: Dict[str, Any], report: SyncReport) -> bool:
        """Import one order; ``False`` when it must be retried on a later run (unmatched SKU or failure)."""
        ref = order_reference(raw)
        try:
            result = self._import(map_order(raw))
        except SkippedOrder:
            report.skipped += 1
        except InvalidChannelOrder as exc:
            report.failed[ref or "?"] = str(exc)
            return False
        except UnmatchedSkuError as exc:
            report.unmatched[ref] = list(exc.skus)
            return False
        except (BusinessRuleViolationError, DomainValidationError) as exc:
            report.failed[ref] = str(exc)[:200]
            return False
        except Exception:
            logger.exception("Cdiscount order import failed unexpectedly")
            report.failed[ref] = "Unexpected error."
            return False
        else:
            if result.duplicate:
                report.duplicates += 1
            else:
                report.imported += 1
        return True

    def _record(self, record: Any, report: SyncReport, started: datetime, problem: Optional[str]) -> None:
        fallback = (started - CURSOR_OVERLAP).strftime("%Y-%m-%dT%H:%M:%SZ")
        if report.error:
            record.cursor = record.cursor
        else:
            record.cursor = min(problem, fallback) if problem else fallback
        record.last_run_at = utc_now()
        record.last_imported, record.last_duplicates, record.last_skipped = report.imported, report.duplicates, report.skipped
        record.last_unmatched = json.dumps(report.unmatched) if report.unmatched else None
        record.last_failed = json.dumps(report.failed) if report.failed else None
        record.last_error = report.error
        self._state.commit()


def status_view(record: Any, configured: bool) -> Dict[str, Any]:
    if record is None:
        return {"configured": configured, "synced": False}
    return {
        "configured": configured, "synced": record.last_run_at is not None, "cursor": record.cursor,
        "last_run_at": record.last_run_at.isoformat() if record.last_run_at else None,
        "imported": record.last_imported, "duplicates": record.last_duplicates, "skipped": record.last_skipped,
        "unmatched": json.loads(record.last_unmatched) if record.last_unmatched else {},
        "failed": json.loads(record.last_failed) if record.last_failed else {},
        "error": record.last_error,
    }
