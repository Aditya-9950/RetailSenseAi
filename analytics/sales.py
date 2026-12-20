"""Live sales analytics: KPIs, trends, rankings. All functions read PostgreSQL directly,
so the numbers include every order received up to this second."""
from datetime import date, datetime, time, timedelta

import pandas as pd
from sqlalchemy import distinct, func, select
from sqlalchemy.orm import Session

from backend.config import settings
from backend.models import Customer, Order, OrderItem, Product


def _bounds(start: date, end: date) -> tuple[datetime, datetime]:
    """Inclusive date range -> half-open datetime range [start 00:00, end+1 00:00)."""
    return datetime.combine(start, time.min), datetime.combine(end + timedelta(days=1), time.min)


def _filtered(stmt, start: date, end: date, category: str | None = None, region: str | None = None,
              cutoff: time | None = None):
    """Apply the standard filters. `stmt` must already join Order, OrderItem and Product.

    `cutoff` ends the range at that time of day on `end` instead of at midnight.
    """
    lo, hi = _bounds(start, end)
    if cutoff is not None:
        hi = datetime.combine(end, cutoff)
    stmt = stmt.where(
        Order.status.in_(settings.VALID_ORDER_STATUSES),
        Order.order_date >= lo,
        Order.order_date < hi,
    )
    if category:
        stmt = stmt.where(Product.category == category)
    if region:
        stmt = stmt.where(Order.region == region)
    return stmt


def _lines():
    """FROM clause shared by all queries: one row per order line."""
    return (
        select()
        .select_from(OrderItem)
        .join(Order, Order.order_id == OrderItem.order_id)
        .join(Product, Product.product_id == OrderItem.product_id)
    )


def summary(db: Session, start: date, end: date, category: str | None = None, region: str | None = None,
            cutoff: time | None = None) -> dict:
    stmt = _lines().add_columns(
        func.coalesce(func.sum(OrderItem.line_total), 0),
        func.count(distinct(Order.order_id)),
        func.count(distinct(Order.customer_id)),
        func.coalesce(func.sum(OrderItem.quantity), 0),
    )
    revenue, orders, customers, units = db.execute(_filtered(stmt, start, end, category, region, cutoff)).one()
    revenue = float(revenue)
    return {
        "revenue": round(revenue, 2),
        "orders": int(orders),
        "customers": int(customers),
        "units_sold": int(units),
        "avg_order_value": round(revenue / orders, 2) if orders else 0.0,
    }


def trends(db: Session, start: date, end: date, granularity: str = "day",
           category: str | None = None, region: str | None = None) -> list[dict]:
    """Revenue and order count per hour, day, week or month. Empty periods are returned as zero."""
    if granularity == "hour":
        bucket = func.extract("hour", Order.order_date)
    else:
        bucket = func.date(Order.order_date)
    stmt = _lines().add_columns(
        bucket.label("bucket"),
        func.sum(OrderItem.line_total).label("revenue"),
        func.count(distinct(Order.order_id)).label("orders"),
    )
    rows = db.execute(_filtered(stmt, start, end, category, region).group_by(bucket)).all()

    if granularity == "hour":
        by_hour = {int(r.bucket): r for r in rows}
        return [
            {"period": f"{h:02d}:00",
             "revenue": round(float(by_hour[h].revenue), 2) if h in by_hour else 0.0,
             "orders": int(by_hour[h].orders) if h in by_hour else 0}
            for h in range(24)
        ]

    days = pd.date_range(start, end, freq="D")
    df = pd.DataFrame(
        {"revenue": [float(r.revenue) for r in rows], "orders": [int(r.orders) for r in rows]},
        index=pd.to_datetime([str(r.bucket) for r in rows]),
    ).reindex(days, fill_value=0)
    if granularity == "week":
        df = df.resample("W-MON", label="left", closed="left").sum()   # weeks start on Monday
    elif granularity == "month":
        df = df.resample("MS").sum()
    return [
        {"period": idx.date().isoformat(), "revenue": round(float(row.revenue), 2), "orders": int(row.orders)}
        for idx, row in df.iterrows()
    ]


def top_products(db: Session, start: date, end: date, limit: int = 10, bottom: bool = False,
                 category: str | None = None, region: str | None = None, sort: str = "revenue") -> list[dict]:
    """Products ranked by revenue (default) or by units sold."""
    revenue, units = func.sum(OrderItem.line_total), func.sum(OrderItem.quantity)
    stmt = _lines().add_columns(
        Product.sku, Product.name, Product.category, units.label("units"), revenue.label("revenue"),
    )
    stmt = _filtered(stmt, start, end, category, region).group_by(Product.sku, Product.name, Product.category)
    key = units if sort == "units" else revenue
    stmt = stmt.order_by(key.asc() if bottom else key.desc(), Product.sku).limit(limit)
    return [
        {"sku": r.sku, "name": r.name, "category": r.category,
         "units": int(r.units), "revenue": round(float(r.revenue), 2)}
        for r in db.execute(stmt)
    ]


def _breakdown(db: Session, column, start: date, end: date, **filters) -> list[dict]:
    revenue = func.sum(OrderItem.line_total)
    stmt = _lines().add_columns(
        column.label("name"), revenue.label("revenue"),
        func.count(distinct(Order.order_id)).label("orders"),
    )
    stmt = _filtered(stmt, start, end, **filters).group_by(column).order_by(revenue.desc())
    rows = db.execute(stmt).all()
    total = sum(float(r.revenue) for r in rows) or 1.0
    return [
        {"name": r.name, "revenue": round(float(r.revenue), 2), "orders": int(r.orders),
         "share": round(100 * float(r.revenue) / total, 1)}
        for r in rows
    ]


def by_category(db: Session, start: date, end: date, region: str | None = None) -> list[dict]:
    return _breakdown(db, Product.category, start, end, region=region)


def by_region(db: Session, start: date, end: date, category: str | None = None) -> list[dict]:
    return _breakdown(db, Order.region, start, end, category=category)


def new_vs_returning(db: Session, start: date, end: date) -> dict:
    """Customers who bought in the period, split by whether it was their first ever purchase."""
    lo, hi = _bounds(start, end)
    buyers = (
        select(Order.customer_id)
        .where(Order.status.in_(settings.VALID_ORDER_STATUSES), Order.order_date >= lo, Order.order_date < hi)
        .distinct()
        .subquery()
    )
    total = db.scalar(select(func.count()).select_from(buyers)) or 0
    new = db.scalar(
        select(func.count())
        .select_from(Customer)
        .join(buyers, buyers.c.customer_id == Customer.customer_id)
        .where(Customer.first_purchase_date >= lo, Customer.first_purchase_date < hi)
    ) or 0
    return {"new": int(new), "returning": int(total - new)}


def recent_orders(db: Session, limit: int = 15) -> list[dict]:
    stmt = (
        select(Order, Customer)
        .join(Customer, Customer.customer_id == Order.customer_id)
        .order_by(Order.order_date.desc())
        .limit(limit)
    )
    return [
        {"order_id": o.order_id, "order_date": o.order_date.isoformat(timespec="seconds"),
         "customer": (f"{c.first_name} {c.last_name}".strip() or c.email), "region": o.region,
         "status": o.status, "total": round(float(o.total), 2), "source": o.source}
        for o, c in db.execute(stmt)
    ]


def filter_options(db: Session) -> dict:
    """Values for the dashboard's category and region filters, plus the data's date range."""
    first, last = db.execute(select(func.min(Order.order_date), func.max(Order.order_date))).one()
    return {
        "categories": sorted(db.scalars(select(Product.category).distinct())),
        "regions": sorted(db.scalars(select(Order.region).distinct())),
        "first_order": first.date().isoformat() if first else None,
        "last_order": last.date().isoformat() if last else None,
    }
