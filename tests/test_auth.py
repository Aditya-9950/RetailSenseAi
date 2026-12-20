"""Admin login and route protection (report test cases TC01-TC03)."""
from datetime import datetime, timedelta, timezone

import pytest
from jose import jwt

from backend.models import AdminUser

PROTECTED = ["/sales/summary", "/sales/today", "/products/top", "/segments", "/forecast",
             "/reports", "/system/status", "/auth/me"]


def test_login_with_valid_password_returns_token(client):
    response = client.post("/auth/login", data={"username": "admin", "password": "correct-horse-battery"})
    assert response.status_code == 200
    body = response.json()
    assert body["token_type"] == "bearer" and body["access_token"] and body["expires_in"] == 3600


def test_login_with_wrong_password_is_refused(client):
    response = client.post("/auth/login", data={"username": "admin", "password": "wrong"})
    assert response.status_code == 401
    assert "access_token" not in response.json()


def test_login_with_unknown_user_is_refused(client):
    assert client.post("/auth/login", data={"username": "nobody", "password": "x"}).status_code == 401


@pytest.mark.parametrize("path", PROTECTED)
def test_protected_routes_need_a_token(client, path):
    assert client.get(path).status_code == 401


def test_expired_token_is_refused(client):
    expired = jwt.encode({"sub": "admin", "exp": datetime.now(timezone.utc) - timedelta(minutes=1)},
                         "test-jwt-secret", algorithm="HS256")
    assert client.get("/sales/summary", headers={"Authorization": f"Bearer {expired}"}).status_code == 401


def test_token_signed_with_another_secret_is_refused(client):
    forged = jwt.encode({"sub": "admin", "exp": datetime.now(timezone.utc) + timedelta(hours=1)},
                        "attacker-secret", algorithm="HS256")
    assert client.get("/sales/summary", headers={"Authorization": f"Bearer {forged}"}).status_code == 401


def test_valid_token_opens_protected_routes(client, auth):
    assert client.get("/auth/me", headers=auth).json()["username"] == "admin"
    assert client.get("/sales/summary", headers=auth).status_code == 200


def test_password_is_stored_as_bcrypt_hash(db):
    admin = db.query(AdminUser).one()
    assert admin.password_hash.startswith("$2") and "correct-horse-battery" not in admin.password_hash
