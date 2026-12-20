"""Fill the database with realistic demo history so the models have something to learn from.

    python -m scripts.seed_demo_data            # a little over two years of orders
    python -m scripts.seed_demo_data --reset    # wipe existing sales data first

A new WooCommerce test store has no past orders, and its REST API does not allow
back-dated orders, so the history is written straight into PostgreSQL (marked
source = "seed"). Every seeded order still passes through the same clean_order()
rules as a live order. Live orders then arrive on top of it through the webhook.

The data is synthetic. It is generated with a fixed random seed, with a growth trend,
weekly and festival seasonality, and customers who behave differently (regulars,
occasional buyers, customers who stopped buying) so that segmentation and forecasting
have real structure to find.
"""
import argparse
from datetime import datetime, timedelta

import numpy as np
from sqlalchemy import delete, func, select

from backend.database import SessionLocal, init_db
from backend.models import (Customer, CustomerSegment, Forecast, ModelMetric, Order, OrderItem, Product,
                            Report, WebhookEvent)
from etl.transform import clean_order
from integration.catalogue import CATALOGUE, FIRST_NAMES, LAST_NAMES, REGIONS, all_products

# Customer types: (share of customers, relative order rate, behaviour)
ARCHETYPES = {
    "regular":    (0.10, 9.0, "active for the whole period"),
    "steady":     (0.22, 3.5, "active for the whole period"),
    "occasional": (0.33, 1.0, "active for the whole period"),
    "fading":     (0.15, 3.0, "stopped buying 3-5 months ago"),
    "gone":       (0.20, 1.5, "bought for a few months, then left"),
}

# How strongly each category sells in each month (1.0 = normal).
MONTH_FACTOR = {
    "Clothing":       {10: 1.8, 11: 1.6, 12: 1.2},          # Diwali and wedding season
    "Electronics":    {10: 1.6, 11: 1.4, 1: 1.15},
    "Home & Kitchen": {10: 1.4, 11: 1.3},
    "Stationery":     {6: 2.0, 7: 1.5, 5: 1.3},             # schools reopen in June
    "Groceries":      {10: 1.15, 11: 1.1},
    "Personal Care":  {4: 1.15, 5: 1.2},
}
CATEGORY_WEIGHT = {"Groceries": 30, "Personal Care": 20, "Home & Kitchen": 14,
                   "Electronics": 12, "Clothing": 14, "Stationery": 10}
WEEKDAY_FACTOR = [0.90, 0.88, 0.92, 0.97, 1.08, 1.30, 1.25]   # Monday .. Sunday


def make_customers(rng: np.random.Generator, n: int, start: datetime, end: datetime) -> list[dict]:
    names, shares = zip(*[(k, v[0]) for k, v in ARCHETYPES.items()])
    region_p = np.array([r[2] for r in REGIONS], dtype=float)
    region_p /= region_p.sum()
    total_days = (end - start).days
    customers = []
    for i in range(n):
        kind = str(rng.choice(names, p=shares))
        first, last = str(rng.choice(FIRST_NAMES)), str(rng.choice(LAST_NAMES))
        state, city, _ = REGIONS[int(rng.choice(len(REGIONS), p=region_p))]
        joined = start + timedelta(days=int(rng.integers(0, max(total_days - 20, 1)) * rng.random() ** 0.6))
        active_until = end
        if kind == "fading":
            active_until = end - timedelta(days=int(rng.integers(90, 160)))
        elif kind == "gone":
            active_until = joined + timedelta(days=int(rng.integers(30, 150)))
        if active_until <= joined:
            joined = active_until - timedelta(days=30)
        customers.append({
            "email": f"{first}.{last}{i + 1}@example.com".lower(), "first_name": first, "last_name": last,
            "state": state, "city": city, "joined": joined, "active_until": active_until,
            "rate": ARCHETYPES[kind][1] * float(rng.uniform(0.6, 1.4)),
            "favourite": str(rng.choice(list(CATALOGUE))),
        })
    return customers


def make_orders(rng: np.random.Generator, customers: list[dict], start: datetime, end: datetime,
                orders_per_day: float) -> list[dict]:
    products = all_products()
    by_category = {c: [p for p in products if p["category"] == c] for c in CATALOGUE}
    categories = list(CATALOGUE)
    joined = np.array([c["joined"].timestamp() for c in customers])
    until = np.array([c["active_until"].timestamp() for c in customers])
    rate = np.array([c["rate"] for c in customers])
    hour_p = np.array([1, 1, 1, 1, 1, 2, 4, 8, 14, 20, 26, 30, 30, 26, 22, 22, 24, 28, 34, 38, 34, 24, 12, 4], float)
    hour_p /= hour_p.sum()

    orders, number, total_days = [], 0, (end - start).days
    for d in range(total_days + 1):
        day = start + timedelta(days=d)
        growth = 0.75 + 0.5 * d / max(total_days, 1)                      # business grows over time
        festival = 1.35 if day.month in (10, 11) else 1.0
        expected = orders_per_day * growth * festival * WEEKDAY_FACTOR[day.weekday()]
        if day.date() == end.date():                                       # today: only up to the current time
            expected *= max(end.hour, 1) / 24
        count = int(rng.poisson(expected * float(rng.uniform(0.85, 1.15))))

        noon = day.replace(hour=12).timestamp()
        weights = np.where((joined <= noon) & (until >= noon), rate, 0.0)
        if count == 0 or weights.sum() == 0:
            continue
        buyers = rng.choice(len(customers), size=count, p=weights / weights.sum())

        for idx in buyers:
            customer = customers[int(idx)]
            hour = int(rng.choice(24, p=hour_p))
            when = day.replace(hour=hour, minute=int(rng.integers(0, 60)), second=int(rng.integers(0, 60)))
            if when > end:
                when = end - timedelta(minutes=int(rng.integers(1, 60)))

            cat_w = np.array([
                CATEGORY_WEIGHT[c] * MONTH_FACTOR.get(c, {}).get(day.month, 1.0)
                * (2.5 if c == customer["favourite"] else 1.0)
                * (1 + (0.6 * d / total_days if c in ("Electronics", "Personal Care") else 0))  # growing categories
                for c in categories
            ])
            cat_w /= cat_w.sum()
            lines = []
            for _ in range(int(rng.choice([1, 2, 3, 4], p=[0.45, 0.30, 0.17, 0.08]))):
                product = by_category[str(rng.choice(categories, p=cat_w))][int(rng.integers(0, 8))]
                quantity = int(rng.choice([1, 2, 3], p=[0.72, 0.21, 0.07]))
                lines.append({"sku": product["sku"], "name": product["name"], "category": product["category"],
                              "quantity": quantity, "price": product["price"],
                              "total": f"{product['price'] * quantity:.2f}"})

            number += 1
            roll = rng.random()
            orders.append({
                "id": f"H{number:06d}",
                "status": "cancelled" if roll < 0.02 else "refunded" if roll < 0.03 else "completed",
                "date_created": when.isoformat(timespec="seconds"),
                "billing": {"email": customer["email"], "first_name": customer["first_name"],
                            "last_name": customer["last_name"], "city": customer["city"],
                            "state": customer["state"], "country": "IN"},
                "line_items": lines,
            })
    return orders


def reset(db) -> None:
    for table in (Report, WebhookEvent, ModelMetric, Forecast, CustomerSegment, OrderItem, Order, Customer, Product):
        db.execute(delete(table))
    db.commit()


def load(db, raw_orders: list[dict]) -> dict:
    """Clean every order with the normal ETL rules, then bulk-insert (much faster than one by one)."""
    cleaned = [clean_order(raw) for raw in raw_orders]

    existing = {p.sku: p for p in db.scalars(select(Product))}
    for p in all_products():
        if p["sku"] not in existing:
            db.add(Product(sku=p["sku"], name=p["name"], category=p["category"], unit_price=p["price"]))
    db.flush()
    product_id = {p.sku: p.product_id for p in db.scalars(select(Product))}

    known = {c.email: c for c in db.scalars(select(Customer))}
    for order in sorted(cleaned, key=lambda o: o["order_date"]):
        c = order["customer"]
        if c["email"] not in known:
            known[c["email"]] = Customer(
                email=c["email"], first_name=c["first_name"], last_name=c["last_name"], city=c["city"],
                region=c["region"], country=c["country"], first_purchase_date=order["order_date"])
            db.add(known[c["email"]])
    db.flush()
    customer_id = {email: c.customer_id for email, c in known.items()}

    db.bulk_insert_mappings(Order, [
        {"order_id": o["order_id"], "customer_id": customer_id[o["customer"]["email"]],
         "order_date": o["order_date"], "status": o["status"], "region": o["region"],
         "total": o["total"], "source": "seed", "received_at": o["order_date"]}
        for o in cleaned
    ])
    db.bulk_insert_mappings(OrderItem, [
        {"order_id": o["order_id"], "product_id": product_id[i["sku"]], "quantity": i["quantity"],
         "unit_price": i["unit_price"], "line_total": i["line_total"]}
        for o in cleaned for i in o["items"]
    ])
    db.commit()
    return {"orders": len(cleaned), "customers": len(known), "products": len(product_id)}


def seed(db, days: int = 800, customers: int = 1200, orders_per_day: float = 38, random_seed: int = 42,
         now: datetime | None = None) -> dict:
    rng = np.random.default_rng(random_seed)
    end = now or datetime.now()
    start = (end - timedelta(days=days)).replace(hour=0, minute=0, second=0, microsecond=0)
    people = make_customers(rng, customers, start, end)
    return load(db, make_orders(rng, people, start, end, orders_per_day))


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed RetailSense with demo sales history")
    parser.add_argument("--days", type=int, default=800, help="days of history (default 800, a little over two years)")
    parser.add_argument("--customers", type=int, default=1200)
    parser.add_argument("--orders-per-day", type=float, default=38)
    parser.add_argument("--reset", action="store_true", help="delete all existing sales data first")
    parser.add_argument("--no-train", action="store_true", help="skip the first segmentation and forecast run")
    args = parser.parse_args()

    init_db()
    with SessionLocal() as db:
        if args.reset:
            reset(db)
        elif db.scalar(select(func.count()).select_from(Order)):
            raise SystemExit("The database already has orders. Use --reset to replace them.")
        print("Generating history ...")
        print("Loaded:", seed(db, args.days, args.customers, args.orders_per_day))
        if not args.no_train:
            from ml.forecasting import run_forecasting
            from ml.segmentation import run_segmentation
            print("Segmenting customers ...")
            print(run_segmentation(db))
            print("Training forecasts (takes a minute) ...")
            print(run_forecasting(db))


if __name__ == "__main__":
    main()
