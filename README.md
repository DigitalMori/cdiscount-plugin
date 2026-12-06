# Cdiscount plugin for ZenShop

Imports Cdiscount Marketplace orders into ZenShop as ordinary marketplace orders (stock deducted, paid, ready to ship) and confirms their shipment back to Cdiscount with carrier and tracking number.

## Which API

Cdiscount's legacy SOAP/XML Marketplace API (`api.cdiscount.com/OrderAPI`) is being retired in favour of the REST **Octopia seller API v2** (documented at dev.cdiscount.com), authenticated with OAuth2 client credentials. This plugin targets the REST API:

| Purpose | Call |
|---|---|
| Token | `POST auth.octopia-io.net/.../protocol/openid-connect/token` (`grant_type=client_credentials`; realm `maas-prod`, or `maas-sandbox`) |
| Orders | `GET {api}/orders?updatedAfter=...&page=N&pageSize=100&channel=CDISCOUNT` with `Authorization: Bearer` and `SellerId` headers |
| Shipment | `POST {api}/orders/{orderId}/shipments` with `carrier`, `trackingNumber`, `trackingUrl` |

No SOAP is used. Offer/stock push (`SubmitOfferPackage` or the REST offers endpoints) is **not implemented** (see below).

## Setup

1. Install the plugin and enable it. Open the plugin settings and fill: client ID, client secret (stored encrypted), seller ID, marketplace (`CDISCOUNT`), and the sandbox toggle if you test.
2. Every product you sell on Cdiscount needs the same SKU in ZenShop (variant or product SKU) as the `sellerProductId` on Cdiscount.
3. Orders are imported every 10 minutes by a background job. Staff with `orders:manage` can also open Cdiscount orders in the back office, or call `POST /api/v1/plugins/cdiscount/import`.

## Behaviour

- Import is idempotent: the core stores `(cdiscount, order id)` on each order and never imports it twice. The cursor (`cdiscount_sync_state`) moves forward with a 5 minute overlap.
- Cancelled, refused, refunded, unpaid and not-yet-accepted orders are skipped (re-read on a later run, so they import once they become valid). Cancelled lines are dropped.
- Orders with unknown SKUs are reported (status endpoint and back office page) and retried on every run; the cursor is held at the oldest unresolved order. They never stop the rest of the batch.
- The order currency must equal the store currency (core rule); otherwise the order is reported as failed.
- Endpoints (permission `orders:manage`): `GET /api/v1/plugins/cdiscount/status`, `POST /import`, `POST /orders/{id}/shipment` (JSON `carrier`, `tracking_number`, `tracking_url`).
- Rate limits: HTTP 429 and 5xx are retried 3 times honouring `Retry-After`; tokens are cached until shortly before expiry and refreshed on a 401. Secrets are never logged.

## Gaps of the core port (not worked around)

- **Automatic shipment confirmation:** the plugin subscribes to the core's `order.status_changed` event; when a Cdiscount order becomes *shipped* it reads carrier and tracking from the carrier plugin (the core's shipment tracking hook) and confirms them to Cdiscount, once per order (table `cdiscount_shipments`). Failures are only logged, never raised into the order flow, and the call runs inside the status-change request. Without a tracking number nothing is sent: staff can send it by hand with `POST /orders/{id}/shipment` (which also records it).
- **No stock sync.** Plugins have no port to read available stock, so quantities are not pushed to Cdiscount. Stock is still deducted when an order is imported.
- Polling uses the plugin background job hook (`get_background_jobs`), which exists.

## Unverified against live API

Built without Cdiscount seller credentials and tested **only with mocked HTTP transports**. Endpoint paths, query parameters, header names, order status values and the JSON field names (`orderId`, `lines[].sellerProductId`, `shippingAddress`, ...) come from the public documentation as recalled and may differ; the mapper accepts a few aliases. Verify in the sandbox before production and adjust `client.py`/`mapper.py`.

## Tests

```
rsync -a --exclude .git --exclude .github --exclude tests --exclude __pycache__ ./ <ZenShop>/app/plugins/cdiscount/
cd <ZenShop> && python -m pytest -q -p tests.conftest ../cdiscount-plugin/tests
```

Licensed under AGPL-3.0.
