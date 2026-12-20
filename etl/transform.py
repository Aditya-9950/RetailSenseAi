"""ETL for one WooCommerce order.

clean_order()  : Transform - validate a raw WooCommerce order (webhook or REST API JSON).
upsert_order() : Load      - write it into The normalised PostgreSQL tables.

Both the live webhook and the bulk REST import use these two functions, so every
order goes through exactly the same cleaning rules.
"""
from datetime import datetime
from typing import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models import Customer, Order, OrderItem, Product

# WooCommerce sends Indian states as two-letter codes; reports read better with names.
INDIA_STATES = {
    "AP": "Andhra Pradesh", "AR": "Arunachal Pradesh", "AS": "Assam", "BR": "Bihar",
    "CT": "Chhattisgarh", "GA": "Goa", "GJ": "Gujarat", "HR": "Haryana",
    "HP": "Himachal Pradesh", "JK": "Jammu and Kashmir", "JH": "Jharkhand", "KA": "Karnataka",
    "KL": "Kerala", "MP": "Madhya Pradesh", "MH": "Maharashtra", "MN": "Manipur",
    "ML": "Meghalaya", "MZ": "Mizoram", "NL": "Nagaland", "OR": "Odisha", "PB": "Punjab",
    "RJ": "Rajasthan", "SK": "Sikkim", "TN": "Tamil Nadu", "TS": "Telangana", "TG": "Telangana",
    "TR": "Tripura", "UK": "Uttarakhand", "UT": "Uttarakhand", "UP": "Uttar Pradesh",
    "WB": "West Bengal", "AN": "Andaman and Nicobar Islands", "CH": "Chandigarh",
    "DN": "Dadra and Nagar Haveli", "DD": "Daman and Diu", "DL": "Delhi", "LD": "Lakshadweep",
    "PY": "Puducherry", "LA": "Ladakh",
}


class InvalidOrder(ValueError):
    """Raised when an order cannot be stored (missing id, no valid line items, ...)."""


def _to_float(value, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _parse_date(value) -> datetime:
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    if not value:
        raise InvalidOrder("order has no date_created")
    try:
        return datetime.fromisoformat(str(value).replace("Z", "")).replace(tzinfo=None)
    except ValueError as exc:
        raise InvalidOrder(f"unreadable order date: {value!r}") from exc


def _region(billing: dict) -> str:
    state = (billing.get("state") or "").strip()
    country = (billing.get("country") or "").strip().upper()
    if not state:
        return country or "Unknown"
    if country in ("IN", "") and state.upper() in INDIA_STATES:
        return INDIA_STATES[state.upper()]
    return state


def clean_order(raw: dict) -> dict:
    """Validate and normalise a raw WooCommerce order. Raises InvalidOrder if unusable."""
    if not isinstance(raw, dict) or not raw.get("id"):
        raise InvalidOrder("order has no id")

    billing = raw.get("billing") or {}
    email = (billing.get("email") or "").strip().lower()
    if not email:
        # Guest checkout without an e-mail: keep the sale, under a placeholder customer.
        email = f"guest-{raw.get('customer_id') or raw['id']}@guest.local"

    items = []
    for line in raw.get("line_items") or []:
        quantity = int(_to_float(line.get("quantity")))
        line_total = _to_float(line.get("total"), default=-1)
        unit_price = _to_float(line.get("price"), default=-1)
        if line_total < 0 and unit_price >= 0:
            line_total = unit_price * quantity
        if unit_price < 0 and quantity > 0:
            unit_price = line_total / quantity
        if quantity <= 0 or line_total < 0:
            continue  # invalid line: skip it, keep the rest of the order
        woo_product_id = line.get("variation_id") or line.get("product_id") or 0
        sku = (line.get("sku") or "").strip() or f"WC-{woo_product_id}"
        items.append({
            "sku": sku,
            "woo_product_id": int(woo_product_id) or None,
            "name": (line.get("name") or sku).strip(),
            "category": (line.get("category") or "").strip(),  # not sent by WooCommerce; used by the seeder
            "quantity": quantity,
            "unit_price": round(unit_price, 2),
            "line_total": round(line_total, 2),
        })
    if not items:
        raise InvalidOrder(f"order {raw['id']} has no valid line items")

    return {
        "order_id": str(raw["id"]),
        "status": (raw.get("status") or "pending").strip().lower(),
        "order_date": _parse_date(raw.get("date_created")),
        "region": _region(billing),
        "total": round(sum(i["line_total"] for i in items), 2),  # product revenue, excl. shipping and tax
        "customer": {
            "email": email,
            "woo_customer_id": int(raw.get("customer_id") or 0) or None,
            "first_name": (billing.get("first_name") or "").strip(),
            "last_name": (billing.get("last_name") or "").strip(),
            "city": (billing.get("city") or "").strip(),
            "region": _region(billing),
            "country": (billing.get("country") or "").strip().upper(),
        },
        "items": items,
    }


def upsert_order(
    db: Session,
    order: dict,
    source: str = "webhook",
    category_lookup: Callable[[dict], str | None] | None = None,
) -> str:
    """Insert or update one cleaned order. Returns "created" or "updated".

    `category_lookup(item)` is called for products we have never seen, to ask the
    store for their category (order webhooks do not carry it).
    The caller commits the transaction.
    """
    # --- customer -----------------------------------------------------------
    c = order["customer"]
    customer = db.scalar(select(Customer).where(Customer.email == c["email"]))
    if customer is None:
        customer = Customer(email=c["email"])
        db.add(customer)
    for field in ("first_name", "last_name", "city", "region", "country"):
        if c[field]:
            setattr(customer, field, c[field])
    if c["woo_customer_id"]:
        customer.woo_customer_id = c["woo_customer_id"]
    if customer.first_purchase_date is None or order["order_date"] < customer.first_purchase_date:
        customer.first_purchase_date = order["order_date"]
    db.flush()

    # --- products -----------------------------------------------------------
    rows = []
    for item in order["items"]:
        product = db.scalar(select(Product).where(Product.sku == item["sku"]))
        if product is None:
            category = item["category"] or (category_lookup(item) if category_lookup else None)
            product = Product(
                sku=item["sku"], name=item["name"], unit_price=item["unit_price"],
                woo_product_id=item["woo_product_id"], category=category or "Uncategorised",
            )
            db.add(product)
            db.flush()
        elif item["woo_product_id"] and product.woo_product_id is None:
            product.woo_product_id = item["woo_product_id"]
        rows.append(OrderItem(
            product_id=product.product_id, quantity=item["quantity"],
            unit_price=item["unit_price"], line_total=item["line_total"],
        ))

    # --- order + line items -------------------------------------------------
    existing = db.get(Order, order["order_id"])
    if existing is None:
        db.add(Order(
            order_id=order["order_id"], customer_id=customer.customer_id,
            order_date=order["order_date"], status=order["status"], region=order["region"],
            total=order["total"], source=source, items=rows,
        ))
        outcome = "created"
    else:
        existing.customer_id = customer.customer_id
        existing.order_date = order["order_date"]
        existing.status = order["status"]
        existing.region = order["region"]
        existing.total = order["total"]
        existing.items = rows  # old line items are deleted (delete-orphan)
        outcome = "updated"
    db.flush()
    return outcome
