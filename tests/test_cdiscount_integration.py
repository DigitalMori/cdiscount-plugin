"""Routes through the real application: guarded by the order-management permission."""

from tests.conftest import client, customer_headers, db_session, registered_customer, setup_test_db  # noqa: F401


def test_routes_require_staff(client, customer_headers):
    base = "/api/v1/plugins/cdiscount"
    assert client.get(f"{base}/status").status_code in (401, 403)
    assert client.post(f"{base}/import").status_code in (401, 403)
    assert client.get(f"{base}/status", headers=customer_headers).status_code == 403
    assert client.post(f"{base}/import", headers=customer_headers).status_code == 403
    body = {"carrier": "DHL", "tracking_number": "T"}
    assert client.post(f"{base}/orders/1/shipment", json=body, headers=customer_headers).status_code == 403
