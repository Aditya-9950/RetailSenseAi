"""WooCommerce REST API integration, run against the stand-in store (report test case TC04)."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from backend.models import AppState, Customer, Order, Product
from integration import woo_client
from scripts.setup_woocommerce_store import create_catalogue
from tests import mock_woocommerce


class FakeApi:
    """Looks like woocommerce.API but talks to the in-process mock store."""

    def __init__(self):
        self.http = TestClient(mock_woocommerce.app)

    def get(self, endpoint, params=None):
        return self.http.get(f"/wp-json/wc/v3/{endpoint}", params=params)

    def post(self, endpoint, data):
        return self.http.post(f"/wp-json/wc/v3/{endpoint}", json=data)


@pytest.fixture()
def store(monkeypatch):
    mock_woocommerce.state.update(products={}, categories={}, orders={}, webhooks={}, next_id=100, deliveries=[])
    api = FakeApi()
    monkeypatch.setattr(woo_client, "get_api", lambda: api)
    create_catalogue(api)
    return api


def place(api, sku: str, quantity: int, email: str) -> dict:
    product = next(p for p in mock_woocommerce.state["products"].values() if p["sku"] == sku)
    return api.post("orders", {"status": "processing", "set_paid": True,
                               "billing": {"first_name": "Ravi", "last_name": "More", "email": email,
                                           "city": "Nashik", "state": "MH", "country": "IN"},
                               "line_items": [{"product_id": product["id"], "quantity": quantity}]}).json()


def test_store_setup_is_repeatable(store):
    assert len(mock_woocommerce.state["products"]) == 48 and len(mock_woocommerce.state["categories"]) == 6
    create_catalogue(store)                                    # running it again adds nothing
    assert len(mock_woocommerce.state["products"]) == 48


def test_first_sync_imports_products_and_orders(db, store):
    place(store, "HOM-007", 1, "ravi@example.com")
    place(store, "GRO-001", 3, "ravi@example.com")
    place(store, "ELE-005", 2, "meera@example.com")

    result = woo_client.sync_all(db)
    assert result["full_import"] and result["products"] == 48
    assert result["orders"] == {"created": 3, "updated": 0, "rejected": 0}

    assert db.scalar(select(func.count()).select_from(Order)) == 3
    assert db.scalar(select(func.count()).select_from(Customer)) == 2
    assert db.scalar(select(func.sum(Order.total))) == 3499 + 3 * 649 + 2 * 3999
    # Category names arrive HTML-escaped ("Home &amp; Kitchen") and must be stored clean.
    assert db.scalar(select(Product.category).where(Product.sku == "HOM-007")) == "Home & Kitchen"
    assert db.get(AppState, woo_client.LAST_SYNC_KEY) is not None


def test_second_sync_adds_only_new_orders_without_duplicates(db, store):
    place(store, "GRO-001", 1, "ravi@example.com")
    woo_client.sync_all(db)
    place(store, "GRO-002", 1, "ravi@example.com")
    result = woo_client.sync_all(db)
    assert not result["full_import"]
    assert db.scalar(select(func.count()).select_from(Order)) == 2
    assert db.scalar(select(func.count()).select_from(Product)) == 48


def test_webhook_for_unknown_product_looks_up_its_category(client, db, store, monkeypatch):
    from backend.config import settings
    from tests.conftest import send_webhook
    monkeypatch.setattr(type(settings), "woo_configured", property(lambda self: True))
    order = place(store, "STA-004", 1, "isha@example.com")          # products not synced yet
    assert send_webhook(client, order).json()["outcome"] == "created"
    assert db.scalar(select(Product.category).where(Product.sku == "STA-004")) == "Stationery"


def test_sync_endpoint_without_api_keys_explains_the_problem(client, auth):
    response = client.post("/sync/woocommerce", headers=auth)
    assert response.status_code == 400 and "WC_URL" in response.json()["detail"]
