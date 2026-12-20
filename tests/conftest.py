"""Test setup. Tests run on an in-memory SQLite database by default, so they need no
PostgreSQL and never touch real data. To run them on PostgreSQL instead:

    TEST_DATABASE_URL=postgresql+psycopg2://user:pass@localhost/retailsense_test pytest
"""
import base64
import hashlib
import hmac
import json
import os
import tempfile
from datetime import datetime

# Settings are read when `backend` is first imported, so set them before that happens.
os.environ["DATABASE_URL"] = os.getenv("TEST_DATABASE_URL", "sqlite:///:memory:")
os.environ["JWT_SECRET"] = "test-jwt-secret"
os.environ["WC_WEBHOOK_SECRET"] = "test-webhook-secret"
os.environ["ENABLE_SCHEDULER"] = "false"
os.environ["ADMIN_USERNAME"] = "admin"
os.environ["ADMIN_PASSWORD"] = "correct-horse-battery"
os.environ["REPORTS_DIR"] = tempfile.mkdtemp(prefix="retailsense-reports-")
for key in ("WC_URL", "WC_CONSUMER_KEY", "WC_CONSUMER_SECRET"):
    os.environ[key] = ""

import pytest
from fastapi.testclient import TestClient

from backend.database import Base, SessionLocal, engine
from backend.main import app

WEBHOOK_URL = "/webhooks/woocommerce/order"


@pytest.fixture()
def client():
    """A fresh, empty database and a running app (with the admin account) for every test."""
    Base.metadata.drop_all(engine)
    with TestClient(app) as test_client:
        yield test_client
    Base.metadata.drop_all(engine)


@pytest.fixture()
def db(client):
    with SessionLocal() as session:
        yield session


@pytest.fixture()
def auth(client) -> dict:
    """Authorization header of a logged-in admin."""
    response = client.post("/auth/login", data={"username": "admin", "password": "correct-horse-battery"})
    assert response.status_code == 200
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def woo_order(order_id: int = 501, email: str = "asha.patil@example.com", status: str = "processing",
              when: datetime | None = None, lines: list[tuple] | None = None) -> dict:
    """An order shaped like the JSON WooCommerce sends. lines = [(sku, name, price, quantity)]."""
    lines = lines or [("GRO-001", "Basmati Rice 5 kg", 649.0, 2), ("PER-001", "Herbal Shampoo 340 ml", 299.0, 1)]
    return {
        "id": order_id, "status": status, "currency": "INR", "customer_id": 7,
        "date_created": (when or datetime.now()).isoformat(timespec="seconds"),
        "billing": {"first_name": "Asha", "last_name": "Patil", "email": email,
                    "city": "Pune", "state": "MH", "country": "IN"},
        "line_items": [
            {"id": i, "name": name, "product_id": 100 + i, "variation_id": 0, "sku": sku,
             "quantity": qty, "price": price, "total": f"{price * qty:.2f}"}
            for i, (sku, name, price, qty) in enumerate(lines, 1)
        ],
    }


def sign(body: bytes, secret: str = "test-webhook-secret") -> str:
    return base64.b64encode(hmac.new(secret.encode(), body, hashlib.sha256).digest()).decode()


def send_webhook(client, order: dict, secret: str = "test-webhook-secret", topic: str = "order.created"):
    body = json.dumps(order).encode()
    return client.post(WEBHOOK_URL, content=body, headers={
        "Content-Type": "application/json", "X-WC-Webhook-Topic": topic,
        "X-WC-Webhook-Signature": sign(body, secret)})
