"""Order cleaning rules."""
from datetime import datetime

import pytest

from etl.transform import InvalidOrder, clean_order
from tests.conftest import woo_order


def test_clean_order_normalises_fields():
    order = clean_order(woo_order(email="  Asha.Patil@Example.COM "))
    assert order["order_id"] == "501"
    assert order["customer"]["email"] == "asha.patil@example.com"
    assert order["region"] == "Maharashtra"                       # state code MH -> name
    assert order["total"] == 1597.0
    assert isinstance(order["order_date"], datetime)


def test_invalid_lines_are_dropped_but_the_order_is_kept():
    raw = woo_order(lines=[("A", "Good", 100.0, 2), ("B", "Zero quantity", 50.0, 0), ("C", "Negative", 50.0, -1)])
    order = clean_order(raw)
    assert [i["sku"] for i in order["items"]] == ["A"] and order["total"] == 200.0


def test_missing_email_becomes_a_guest_customer():
    raw = woo_order()
    raw["billing"]["email"] = ""
    assert clean_order(raw)["customer"]["email"] == "guest-7@guest.local"


def test_missing_sku_falls_back_to_the_product_id():
    raw = woo_order()
    raw["line_items"][0]["sku"] = ""
    assert clean_order(raw)["items"][0]["sku"] == "WC-101"


def test_foreign_state_is_kept_as_given():
    raw = woo_order()
    raw["billing"].update(state="CA", country="US")
    assert clean_order(raw)["region"] == "CA"


@pytest.mark.parametrize("broken", [
    {}, {"id": 5, "date_created": "2026-01-01T10:00:00", "line_items": []},
    {"id": 5, "line_items": [{"sku": "A", "quantity": 1, "price": 10, "total": "10"}]},          # no date
    {"id": 5, "date_created": "not a date", "line_items": [{"sku": "A", "quantity": 1, "total": "10"}]},
])
def test_unusable_orders_raise(broken):
    with pytest.raises(InvalidOrder):
        clean_order(broken)
