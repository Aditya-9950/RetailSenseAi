"""Real-time ingestion through the WooCommerce webhook (report test cases TC05-TC07)."""
from sqlalchemy import func, select

from backend.models import Customer, Order, OrderItem, Product, WebhookEvent
from tests.conftest import WEBHOOK_URL, send_webhook, woo_order


def count(db, model) -> int:
    return db.scalar(select(func.count()).select_from(model))


def test_signed_order_is_stored_and_shows_on_the_dashboard(client, db, auth):
    response = send_webhook(client, woo_order())
    assert response.status_code == 200 and response.json()["outcome"] == "created"

    order = db.get(Order, "501")
    assert order.total == 649 * 2 + 299 and order.region == "Maharashtra" and order.source == "webhook"
    assert count(db, OrderItem) == 2 and count(db, Customer) == 1

    today = client.get("/sales/today", headers=auth).json()
    assert today["today"]["orders"] == 1 and today["today"]["revenue"] == 1597.0
    assert today["recent_orders"][0]["order_id"] == "501"


def test_invalid_signature_is_rejected_and_nothing_is_stored(client, db):
    response = send_webhook(client, woo_order(), secret="wrong-secret")
    assert response.status_code == 401
    assert count(db, Order) == 0
    assert db.scalars(select(WebhookEvent)).one().outcome == "rejected"


def test_missing_signature_is_rejected(client, db):
    assert client.post(WEBHOOK_URL, json=woo_order()).status_code == 401
    assert count(db, Order) == 0


def test_same_webhook_twice_stores_one_order(client, db):
    assert send_webhook(client, woo_order()).json()["outcome"] == "created"
    assert send_webhook(client, woo_order()).json()["outcome"] == "updated"
    assert count(db, Order) == 1 and count(db, OrderItem) == 2 and count(db, Customer) == 1


def test_cancelled_order_no_longer_counts_as_revenue(client, auth):
    send_webhook(client, woo_order())
    send_webhook(client, woo_order(status="cancelled"), topic="order.updated")
    assert client.get("/sales/today", headers=auth).json()["today"] == {
        "revenue": 0.0, "orders": 0, "customers": 0, "units_sold": 0, "avg_order_value": 0.0}


def test_order_without_valid_lines_is_rejected_and_logged(client, db):
    bad = woo_order(lines=[("GRO-001", "Basmati Rice 5 kg", 649.0, 0)])     # quantity 0
    response = send_webhook(client, bad)
    assert response.status_code == 200 and response.json()["status"] == "rejected"
    assert count(db, Order) == 0
    assert "no valid line items" in db.scalars(select(WebhookEvent)).one().detail


def test_returning_customer_is_not_duplicated(client, db):
    send_webhook(client, woo_order(order_id=501))
    send_webhook(client, woo_order(order_id=502))
    assert count(db, Customer) == 1 and count(db, Order) == 2 and count(db, Product) == 2


def test_woocommerce_test_ping_is_answered(client, db):
    response = client.post(WEBHOOK_URL, content=b"webhook_id=12",
                           headers={"Content-Type": "application/x-www-form-urlencoded"})
    assert response.status_code == 200 and response.json() == {"status": "pong"}
    assert count(db, Order) == 0
