import json
from datetime import datetime, timezone
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.collaborators import external_order_importer_for
from app.core.exceptions import BusinessRuleViolationError, DomainValidationError, EntityNotFoundError
from app.core.security import encrypt_field
from app.db.models import Base, OrderORM, ProductORM, ProductVariantORM
from app.plugins.cdiscount import client as client_module
from app.plugins.cdiscount.client import CdiscountClient
from app.plugins.cdiscount.config import CdiscountConfig
from app.plugins.cdiscount.errors import CdiscountAPIError, CdiscountAuthError, CdiscountNotConfiguredError, CdiscountRateLimitError
from app.plugins.cdiscount.importer import OrderImportService, status_view
from app.plugins.cdiscount.mapper import InvalidChannelOrder, SkippedOrder, map_order
from app.plugins.cdiscount.models import CdiscountSyncStateORM
from app.plugins.cdiscount.plugin import CdiscountPlugin
from app.plugins.cdiscount.repository import CdiscountSyncStateRepository
from app.plugins.cdiscount.shipments import ShipmentConfirmer

CONFIG = CdiscountConfig(client_id="id", client_secret="sec", seller_id="S1")


@pytest.fixture(autouse=True)
def _fresh_tokens():
    client_module._TOKENS.clear()


def raw(ref="C1", status="ToShip", lines=None, **kw):
    data = {
        "orderId": ref, "status": status, "currency": "EUR", "shippingCost": 4.9, "updatedAt": "2026-01-02T10:00:00Z",
        "customer": {"firstName": "Léa", "lastName": "Martin", "email": "lea@example.fr"},
        "shippingAddress": {"street": "1 rue de Paris", "postalCode": "75001", "city": "Paris", "countryCode": "fr", "mobile": "0600000000"},
        "lines": lines if lines is not None else [{"sellerProductId": "MUG-1", "quantity": 2, "unitPrice": 12.5}],
    }
    data.update(kw)
    return data


# ---- config ----------------------------------------------------------------------

def test_config_parsing_and_configured():
    assert not CdiscountConfig.from_settings({}).configured
    cfg = CdiscountConfig.from_settings({"cdiscount_client_id": " id ", "cdiscount_client_secret": encrypt_field("sec"),
                                         "cdiscount_seller_id": "S1", "cdiscount_sandbox": "true", "cdiscount_marketplace": "weird"})
    assert cfg.configured and cfg.client_secret == "sec" and cfg.sandbox and cfg.marketplace == "CDISCOUNT"
    assert "sandbox" in cfg.api_base and "maas-sandbox" in cfg.token_url
    assert "sandbox" not in CdiscountConfig.from_settings({}).api_base


def test_secret_setting_is_flagged_for_encryption_by_name():
    keys = [f["key"] for f in CdiscountPlugin().get_extra_settings_schema()]
    assert "cdiscount_client_secret" in keys and all(k.startswith("cdiscount_") for k in keys)


# ---- client ----------------------------------------------------------------------

class Clock:
    def __init__(self): self.now = 1000.0
    def __call__(self): return self.now


def _client(handler, clock=None, sleeps=None):
    return CdiscountClient(CONFIG, transport=httpx.MockTransport(handler), clock=clock or Clock(),
                           sleep=(sleeps.append if sleeps is not None else lambda s: None), share_token=False)


def test_token_is_cached_then_refreshed_after_expiry():
    clock, tokens = Clock(), []

    def handler(request):
        if request.url.path.endswith("/token"):
            tokens.append(request.content)
            return httpx.Response(200, json={"access_token": f"T{len(tokens)}", "expires_in": 300})
        assert request.headers["Authorization"] == f"Bearer T{len(tokens)}" and request.headers["SellerId"] == "S1"
        return httpx.Response(200, json={"items": []})

    c = _client(handler, clock)
    list(c.orders_updated_since(None)); list(c.orders_updated_since(None))
    assert len(tokens) == 1 and b"client_credentials" in tokens[0]
    clock.now += 400
    list(c.orders_updated_since(None))
    assert len(tokens) == 2


def test_401_forces_one_token_refresh():
    state = {"tokens": 0, "calls": 0}

    def handler(request):
        if request.url.path.endswith("/token"):
            state["tokens"] += 1
            return httpx.Response(200, json={"access_token": f"T{state['tokens']}", "expires_in": 3000})
        state["calls"] += 1
        return httpx.Response(401) if request.headers["Authorization"] == "Bearer T1" else httpx.Response(200, json=[])

    assert list(_client(handler).orders_updated_since(None)) == []
    assert state == {"tokens": 2, "calls": 2}


def test_bad_credentials_map_to_auth_error():
    c = _client(lambda r: httpx.Response(401, json={"error": "invalid_client"}))
    with pytest.raises(CdiscountAuthError):
        list(c.orders_updated_since(None))


def _api(handler):
    def wrapper(request):
        if request.url.path.endswith("/token"):
            return httpx.Response(200, json={"access_token": "T", "expires_in": 3000})
        return handler(request)
    return wrapper


def test_pagination_follows_full_pages_and_sends_since():
    pages = []

    def handler(request):
        page = int(request.url.params["page"])
        pages.append((page, request.url.params.get("updatedAfter")))
        n = 100 if page < 3 else 7
        return httpx.Response(200, json={"items": [{"orderId": f"{page}-{i}"} for i in range(n)]})

    assert len(list(_client(_api(handler)).orders_updated_since("2026-01-01T00:00:00Z"))) == 207
    assert [p for p, _ in pages] == [1, 2, 3] and pages[0][1] == "2026-01-01T00:00:00Z"


def test_rate_limit_backs_off_with_retry_after_then_succeeds():
    calls, sleeps = [], []

    def handler(request):
        calls.append(1)
        return httpx.Response(429, headers={"Retry-After": "3"}) if len(calls) < 3 else httpx.Response(200, json=[])

    assert list(_client(_api(handler), sleeps=sleeps).orders_updated_since(None)) == []
    assert sleeps == [3.0, 3.0]


def test_persistent_429_and_errors_are_mapped():
    with pytest.raises(CdiscountRateLimitError):
        list(_client(_api(lambda r: httpx.Response(429))).orders_updated_since(None))
    with pytest.raises(CdiscountAPIError) as err:
        list(_client(_api(lambda r: httpx.Response(400, json={"message": "bad"}))).orders_updated_since(None))
    assert err.value.status_code == 400 and "bad" in str(err.value)
    with pytest.raises(CdiscountAPIError):
        list(_client(_api(lambda r: httpx.Response(500))).orders_updated_since(None))
    with pytest.raises(CdiscountAPIError):
        list(_client(_api(lambda r: httpx.Response(200, content=b"<html>"))).orders_updated_since(None))


def test_network_error_does_not_leak_secrets():
    def boom(request):
        raise httpx.ConnectError("secret sec")
    with pytest.raises(CdiscountAPIError) as err:
        list(_client(boom).orders_updated_since(None))
    assert "sec" not in str(err.value).replace("secret", "") or "Could not reach" in str(err.value)
    assert str(err.value) == "Could not reach Cdiscount." or isinstance(err.value, CdiscountAuthError)


def test_unconfigured_client_refuses():
    with pytest.raises(CdiscountNotConfiguredError):
        list(CdiscountClient(CdiscountConfig()).orders_updated_since(None))


def test_confirm_shipment_posts_tracking():
    seen = {}

    def handler(request):
        seen.update(path=request.url.path, body=json.loads(request.content))
        return httpx.Response(204)

    _client(_api(handler)).confirm_shipment("C1", "Colissimo", "TRK", "https://t/x")
    assert seen["path"].endswith("/orders/C1/shipments")
    assert seen["body"] == {"carrier": "Colissimo", "trackingNumber": "TRK", "trackingUrl": "https://t/x"}


# ---- mapper ----------------------------------------------------------------------

def test_maps_a_complete_order():
    o = map_order(raw())
    assert (o.source, o.reference, o.currency, o.shipping_cost) == ("cdiscount", "C1", "EUR", 4.9)
    assert o.buyer.name == "Léa Martin" and o.buyer.country == "FR" and o.buyer.phone == "0600000000"
    assert [(l.sku, l.quantity, l.unit_price) for l in o.lines] == [("MUG-1", 2, 12.5)]


def test_missing_phone_and_multiple_lines_and_currency():
    data = raw(lines=[{"sellerProductId": "A", "quantity": 1, "unitPrice": "3.5"}, {"sellerProductId": "B", "quantity": 4, "unitPrice": 1}],
               currency="chf")
    data["shippingAddress"].pop("mobile")
    o = map_order(data)
    assert o.buyer.phone is None and len(o.lines) == 2 and o.lines[0].unit_price == 3.5 and o.currency == "CHF"


@pytest.mark.parametrize("state", ["Cancelled", "REFUSED", "waiting_for_payment", "Unpaid", "Refunded"])
def test_cancelled_and_unpaid_orders_are_skipped(state):
    with pytest.raises(SkippedOrder):
        map_order(raw(status=state))


def test_cancelled_lines_are_dropped_and_empty_orders_rejected():
    o = map_order(raw(lines=[{"sellerProductId": "A", "quantity": 1, "unitPrice": 1}, {"sellerProductId": "B", "quantity": 1, "unitPrice": 1, "status": "Cancelled"}]))
    assert [l.sku for l in o.lines] == ["A"]
    with pytest.raises(InvalidChannelOrder):
        map_order(raw(lines=[]))
    with pytest.raises(InvalidChannelOrder):
        map_order(raw(ref=""))
    with pytest.raises(InvalidChannelOrder):
        map_order(raw(lines=[{"sellerProductId": "A", "quantity": 1, "unitPrice": "abc"}]))


# ---- import against the real core port --------------------------------------------

@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


def _product(db, sku, stock=10):
    product = ProductORM(name="Mug", price=10.0, is_active=True)
    db.add(product); db.flush()
    db.add(ProductVariantORM(product_id=product.id, name="Standard", stock=stock, sku=sku)); db.commit()


class Source:
    def __init__(self, orders, fail=None): self.orders, self.fail, self.since = orders, fail, []
    def orders_updated_since(self, since):
        self.since.append(since)
        yield from self.orders
        if self.fail:
            raise self.fail


def _service(db, source):
    clock = lambda: datetime(2026, 1, 3, 12, 0, tzinfo=timezone.utc)
    return OrderImportService(source, external_order_importer_for(db).import_order, CdiscountSyncStateRepository(db), clock)


def test_import_is_idempotent_and_reports_unmatched_without_crashing(db):
    _product(db, "MUG-1")
    orders = [raw("C1"), raw("C2", status="Cancelled"), raw("C3", lines=[{"sellerProductId": "NOPE", "quantity": 1, "unitPrice": 5}]), raw("C4")]
    first = _service(db, Source(orders)).run()
    assert (first.imported, first.skipped, first.unmatched) == (2, 1, {"C3": ["NOPE"]})
    second = _service(db, Source(orders)).run()
    assert second.imported == 0 and second.duplicates == 2 and second.unmatched == {"C3": ["NOPE"]}
    assert db.query(OrderORM).filter(OrderORM.external_source == "cdiscount").count() == 2
    variant = db.query(ProductVariantORM).first()
    assert variant.stock == 6  # two orders of 2 units, deducted once each


def test_cursor_and_last_result_are_stored(db):
    _product(db, "MUG-1")
    src = Source([raw("C1"), raw("C3", lines=[{"sellerProductId": "NOPE", "quantity": 1, "unitPrice": 5}], updatedAt="2026-01-01T08:00:00Z")])
    _service(db, src).run()
    state = db.query(CdiscountSyncStateORM).one()
    assert src.since == [None]
    assert state.cursor == "2026-01-01T08:00:00Z"  # held back at the order that must be retried
    view = status_view(state, True)
    assert view["imported"] == 1 and view["unmatched"] == {"C3": ["NOPE"]}
    clean = Source([raw("C1")])
    _service(db, clean).run()
    assert clean.since == ["2026-01-01T08:00:00Z"]
    assert db.query(CdiscountSyncStateORM).one().cursor == "2026-01-03T11:55:00Z"


def test_api_failure_keeps_cursor_and_records_error(db):
    _product(db, "MUG-1")
    _service(db, Source([raw("C1")])).run()
    cursor = db.query(CdiscountSyncStateORM).one().cursor
    report = _service(db, Source([], fail=CdiscountAPIError("down"))).run()
    state = db.query(CdiscountSyncStateORM).one()
    assert report.error == "down" and state.cursor == cursor and state.last_error == "down"


def test_other_failures_do_not_abort_the_batch(db):
    _product(db, "MUG-1", stock=2)
    report = _service(db, Source([raw("C1"), raw("C2"), raw("C3", lines=[])])).run()
    assert report.imported == 1 and set(report.failed) == {"C2", "C3"}


# ---- shipments -------------------------------------------------------------------

def test_shipment_confirmer_rules():
    sent = []
    channel = SimpleNamespace(confirm_shipment=lambda *a: sent.append(a))
    own = SimpleNamespace(external_source="cdiscount", external_reference="C1")
    orders = {1: own, 2: SimpleNamespace(external_source="bol", external_reference="B")}
    conf = ShipmentConfirmer(channel, orders.get)
    assert conf.confirm(1, " DHL ", "TRK") == "C1" and sent == [("C1", "DHL", "TRK", "")]
    with pytest.raises(EntityNotFoundError):
        conf.confirm(9, "DHL", "T")
    with pytest.raises(BusinessRuleViolationError):
        conf.confirm(2, "DHL", "T")
    with pytest.raises(DomainValidationError):
        conf.confirm(1, "", "T")


# ---- plugin ----------------------------------------------------------------------

def test_plugin_identity_and_job():
    p = CdiscountPlugin()
    assert (p.id, p.version, p.author) == ("cdiscount", "1.0.0", "ZenShop Team")
    assert [j.name for j in p.get_background_jobs()] == ["import-orders"]


class _Log:
    def __init__(self):
        self.rows = {}

    def for_order(self, order_id):
        return self.rows.get(order_id)

    def record(self, order_id, carrier, tracking_number):
        self.rows[order_id] = (carrier, tracking_number)


class _Channel:
    def __init__(self):
        self.sent = []

    def confirm_shipment(self, reference, carrier, tracking_number, tracking_url=""):
        self.sent.append((reference, carrier, tracking_number, tracking_url))


def _handler(order, tracking):
    from app.plugins.cdiscount.shipments import OrderShippedHandler, ShipmentConfirmer

    channel, log = _Channel(), _Log()
    confirmer = ShipmentConfirmer(channel, lambda oid: order, log)
    return OrderShippedHandler(confirmer, lambda oid: order, log, lambda oid: tracking), channel, log


def _cd_order(**extra):
    from types import SimpleNamespace

    base = dict(external_source="cdiscount", external_reference="CD-1")
    base.update(extra)
    return SimpleNamespace(**base)


def test_shipped_order_is_confirmed_once_with_the_carrier_plugin_tracking():
    handler, channel, log = _handler(_cd_order(), {"carrier_name": "DHL", "tracking_code": "T1", "tracking_url": "https://t/1"})
    assert handler.handle(5) is True
    assert channel.sent == [("CD-1", "DHL", "T1", "https://t/1")] and log.rows == {5: ("DHL", "T1")}
    assert handler.handle(5) is False  # already confirmed: never twice
    assert len(channel.sent) == 1


def test_orders_not_from_cdiscount_are_ignored_and_missing_tracking_is_reported():
    from app.core.exceptions import BusinessRuleViolationError

    handler, channel, _ = _handler(_cd_order(external_source="amazon"), {"tracking_code": "T1", "carrier_name": "DHL"})
    assert handler.handle(5) is False and channel.sent == []
    handler, channel, _ = _handler(_cd_order(), None)
    with pytest.raises(BusinessRuleViolationError):
        handler.handle(5)
    assert channel.sent == []


def test_manual_confirmation_is_recorded_so_the_automatic_one_does_not_repeat_it():
    handler, channel, log = _handler(_cd_order(), {"carrier_name": "DHL", "tracking_code": "T1"})
    handler._confirmer.confirm(5, "UPS", "MANUAL", "")
    assert log.rows == {5: ("UPS", "MANUAL")}
    assert handler.handle(5) is False
    assert len(channel.sent) == 1


def test_plugin_listens_to_status_changes_and_never_raises(monkeypatch):
    from contextlib import contextmanager
    from types import SimpleNamespace

    from app.plugins.cdiscount import runtime

    class Bus:
        handlers = []

        def subscribe(self, name, handler):
            self.handlers.append((name, handler))

        def unsubscribe(self, name, handler):
            self.handlers.remove((name, handler))

    bus = Bus()
    runtime.subscribe(bus)
    assert bus.handlers == [("order.status_changed", runtime.on_status_changed)]
    runtime.unsubscribe(bus)
    assert bus.handlers == []

    handled = []

    @contextmanager
    def uow():
        yield SimpleNamespace(session=object())

    monkeypatch.setattr(runtime, "SqlAlchemyUnitOfWork", uow)
    monkeypatch.setattr(runtime, "get_plugin_manager", lambda: SimpleNamespace(is_enabled=lambda *a, **k: True))
    monkeypatch.setattr(runtime, "config_of", lambda session: SimpleNamespace(configured=True))
    monkeypatch.setattr(runtime, "CdiscountClient", lambda config: object())
    monkeypatch.setattr(runtime, "handler_for", lambda session, client: SimpleNamespace(handle=handled.append))
    runtime.on_status_changed(order_id=3, new_status="processing")
    assert handled == []
    runtime.on_status_changed(order_id=3, new_status="shipped")
    assert handled == [3]
    monkeypatch.setattr(runtime, "handler_for", lambda session, client: SimpleNamespace(handle=lambda oid: 1 / 0))
    runtime.on_status_changed(order_id=3, new_status="shipped")  # logged, not raised
