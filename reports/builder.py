"""Builds the analysis report for a day, week, month or custom date range."""
import calendar
from datetime import date, datetime, timedelta

from sqlalchemy import distinct, func, select
from sqlalchemy.orm import Session

from analytics import sales
from backend.config import settings
from backend.models import CustomerSegment, Forecast, Order

REPORT_TYPES = ("daily", "weekly", "monthly", "custom")


def report_period(kind: str, day: date, end: date | None = None) -> tuple[date, date]:
    """Turn the admin's choice into an inclusive (start, end) date range."""
    if kind == "daily":
        return day, day
    if kind == "weekly":                                   # Monday to Sunday
        start = day - timedelta(days=day.weekday())
        return start, start + timedelta(days=6)
    if kind == "monthly":                                  # 1st to last day of the month
        last = calendar.monthrange(day.year, day.month)[1]
        return day.replace(day=1), day.replace(day=last)
    if kind == "custom":
        if end is None:
            raise ValueError("a custom report needs an end date")
        if end < day:
            raise ValueError("end date is before start date")
        return day, end
    raise ValueError(f"unknown report type: {kind}")


def comparison_period(kind: str, start: date, end: date) -> tuple[date, date]:
    """The period the report is compared with."""
    if kind == "daily":                                    # same weekday, previous week
        return start - timedelta(days=7), end - timedelta(days=7)
    if kind == "weekly":
        return start - timedelta(days=7), end - timedelta(days=7)
    if kind == "monthly":                                  # the whole previous month
        prev_end = start - timedelta(days=1)
        return prev_end.replace(day=1), prev_end
    length = (end - start).days + 1                        # custom: equal-length period just before
    return start - timedelta(days=length), start - timedelta(days=1)


def pct_change(current: float, previous: float) -> float | None:
    if not previous:
        return None                                        # no baseline to compare with
    return round((current - previous) / previous * 100, 1)


def _title(kind: str, start: date, end: date) -> str:
    if kind == "daily":
        return f"Daily Sales Report - {start:%d %b %Y} ({start:%A})"
    if kind == "weekly":
        return f"Weekly Sales Report - {start:%d %b} to {end:%d %b %Y}"
    if kind == "monthly":
        return f"Monthly Sales Report - {start:%B %Y}"
    return f"Sales Report - {start:%d %b %Y} to {end:%d %b %Y}"


def _segments_of_buyers(db: Session, start: date, end: date) -> list[dict]:
    """Which customer segments the period's buyers belong to."""
    lo, hi = sales._bounds(start, end)
    rows = db.execute(
        select(CustomerSegment.segment_label,
               func.count(distinct(Order.customer_id)).label("customers"),
               func.sum(Order.total).label("revenue"))
        .join(Order, Order.customer_id == CustomerSegment.customer_id)
        .where(Order.status.in_(settings.VALID_ORDER_STATUSES), Order.order_date >= lo, Order.order_date < hi)
        .group_by(CustomerSegment.segment_label)
        .order_by(func.sum(Order.total).desc())
    ).all()
    return [{"segment": r.segment_label, "customers": int(r.customers), "revenue": round(float(r.revenue), 2)}
            for r in rows]


def _next_forecast(db: Session) -> list[dict]:
    """Forecast for the next forecast week, per category."""
    first = db.scalar(select(func.min(Forecast.period)).where(Forecast.period >= date.today()))
    if first is None:
        first = db.scalar(select(func.min(Forecast.period)))
    if first is None:
        return []
    rows = db.scalars(select(Forecast).where(Forecast.period == first).order_by(Forecast.predicted.desc()))
    return [
        {"category": f.category, "week_starting": f.period.isoformat(), "predicted": float(f.predicted),
         "lower": float(f.lower_bound), "upper": float(f.upper_bound), "model": f.model,
         "mape": float(f.mape) if f.mape is not None else None}
        for f in rows
    ]


def build_report(db: Session, kind: str, day: date, end: date | None = None) -> dict:
    """Compute every figure in the report. The result is plain JSON-serialisable data."""
    start, end = report_period(kind, day, end)
    prev_start, prev_end = comparison_period(kind, start, end)

    current = sales.summary(db, start, end)
    previous = sales.summary(db, prev_start, prev_end)
    labels = {"revenue": "Total revenue", "orders": "Orders", "customers": "Customers",
              "units_sold": "Units sold", "avg_order_value": "Average order value"}
    kpis = [
        {"key": key, "label": label, "current": current[key], "previous": previous[key],
         "change_pct": pct_change(current[key], previous[key]),
         "is_money": key in ("revenue", "avg_order_value")}
        for key, label in labels.items()
    ]

    days = (end - start).days + 1
    granularity = "hour" if days == 1 else "day" if days <= 62 else "week" if days <= 370 else "month"

    return {
        "report_type": kind,
        "title": _title(kind, start, end),
        "store": settings.STORE_NAME,
        "currency": settings.CURRENCY_SYMBOL,
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "compare_start": prev_start.isoformat(),
        "compare_end": prev_end.isoformat(),
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "kpis": kpis,
        "trend_granularity": granularity,
        "trend": sales.trends(db, start, end, granularity),
        "top_products": sales.top_products(db, start, end, limit=10),
        "categories": sales.by_category(db, start, end),
        "regions": sales.by_region(db, start, end),
        "customers": sales.new_vs_returning(db, start, end),
        "segments": _segments_of_buyers(db, start, end),
        "forecast": _next_forecast(db),
    }
