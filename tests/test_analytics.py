"""Sales analytics against hand-checked numbers (report test case TC08)."""
from datetime import date, datetime, timedelta

from tests.conftest import send_webhook, woo_order

D1, D2 = datetime(2026, 3, 2, 10, 30), datetime(2026, 3, 4, 18, 5)      # a Monday and a Wednesday
RANGE = {"start": "2026-03-01", "end": "2026-03-07"}


def load(client):
    send_webhook(client, woo_order(1, "a@example.com", when=D1, lines=[("GRO-001", "Rice", 600.0, 1)]))
    send_webhook(client, woo_order(2, "b@example.com", when=D1, lines=[("ELE-001", "Earbuds", 2000.0, 2)]))
    send_webhook(client, woo_order(3, "a@example.com", when=D2, lines=[("GRO-001", "Rice", 600.0, 3)]))
    send_webhook(client, woo_order(4, "c@example.com", when=D2, status="cancelled",
                                   lines=[("ELE-001", "Earbuds", 2000.0, 5)]))


def test_summary_matches_manual_calculation(client, auth):
    load(client)
    current = client.get("/sales/summary", params=RANGE, headers=auth).json()["current"]
    # 600 + 4000 + 1800 = 6400 from 3 valid orders by 2 customers; the cancelled order is excluded.
    assert current == {"revenue": 6400.0, "orders": 3, "customers": 2, "units_sold": 6,
                       "avg_order_value": round(6400 / 3, 2)}


def test_daily_trend_fills_empty_days_with_zero(client, auth):
    load(client)
    trend = client.get("/sales/trends", params=RANGE, headers=auth).json()
    assert len(trend) == 7
    assert {p["period"]: p["revenue"] for p in trend if p["revenue"]} == {"2026-03-02": 4600.0, "2026-03-04": 1800.0}


def test_weekly_trend_starts_on_monday(client, auth):
    load(client)
    trend = client.get("/sales/trends", params={**RANGE, "granularity": "week"}, headers=auth).json()
    assert {"period": "2026-03-02", "revenue": 6400.0, "orders": 3} in trend


def test_top_and_bottom_products(client, auth):
    load(client)
    top = client.get("/products/top", params=RANGE, headers=auth).json()
    assert [(p["sku"], p["revenue"], p["units"]) for p in top] == [("ELE-001", 4000.0, 2), ("GRO-001", 2400.0, 4)]
    bottom = client.get("/products/top", params={**RANGE, "bottom": True, "limit": 1}, headers=auth).json()
    assert bottom[0]["sku"] == "GRO-001"


def test_products_can_be_ranked_by_units(client, auth):
    load(client)
    by_units = client.get("/products/top", params={**RANGE, "sort": "units"}, headers=auth).json()
    assert [(p["sku"], p["units"]) for p in by_units] == [("GRO-001", 4), ("ELE-001", 2)]
    assert client.get("/products/top", params={**RANGE, "sort": "price"}, headers=auth).status_code == 422


def test_region_breakdown_shares_add_up(client, auth):
    load(client)
    regions = client.get("/sales/regions", params=RANGE, headers=auth).json()
    assert regions == [{"name": "Maharashtra", "revenue": 6400.0, "orders": 3, "share": 100.0}]


def test_start_after_end_is_a_validation_error(client, auth):
    response = client.get("/sales/summary", params={"start": "2026-03-07", "end": "2026-03-01"}, headers=auth)
    assert response.status_code == 422


def test_new_vs_returning_customers(client, db):
    from analytics.sales import new_vs_returning
    load(client)
    assert new_vs_returning(db, date(2026, 3, 1), date(2026, 3, 7)) == {"new": 2, "returning": 0}
    send_webhook(client, woo_order(9, "a@example.com", when=D2 + timedelta(days=30)))
    assert new_vs_returning(db, date(2026, 4, 1), date(2026, 4, 30)) == {"new": 0, "returning": 1}
