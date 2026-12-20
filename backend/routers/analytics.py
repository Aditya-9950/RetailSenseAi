"""Read-only API for the dashboard: sales, segments and forecasts. All routes need a login."""
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from analytics import sales
from backend.auth import current_admin
from backend.config import settings
from backend.database import get_db
from backend.models import Customer, CustomerSegment, Forecast, ModelMetric
from ml.forecasting import weekly_sales
from ml.segmentation import segment_summary

router = APIRouter(dependencies=[Depends(current_admin)])


def _range(start: date | None, end: date | None) -> tuple[date, date]:
    """Default range: the last 30 days up to today."""
    end = end or date.today()
    start = start or end - timedelta(days=29)
    if start > end:
        raise HTTPException(422, "start date is after end date")
    return start, end


# --------------------------------------------------------------------------- sales
@router.get("/sales/summary", tags=["Sales"])
def sales_summary(start: date | None = None, end: date | None = None, category: str | None = None,
                  region: str | None = None, db: Session = Depends(get_db)):
    """KPIs for the range, with the change against the equal-length period just before it."""
    start, end = _range(start, end)
    length = (end - start).days + 1
    current = sales.summary(db, start, end, category, region)
    previous = sales.summary(db, start - timedelta(days=length), start - timedelta(days=1), category, region)
    change = {
        key: round((current[key] - previous[key]) / previous[key] * 100, 1) if previous[key] else None
        for key in current
    }
    return {"start": start, "end": end, "currency": settings.CURRENCY_SYMBOL,
            "current": current, "previous": previous, "change_pct": change}


@router.get("/sales/today", tags=["Sales"])
def sales_today(db: Session = Depends(get_db)):
    """Today's live numbers, hour by hour, compared with the same weekday last week up to the same time."""
    now = datetime.now()
    today, last_week = now.date(), now.date() - timedelta(days=7)
    return {
        "date": today, "currency": settings.CURRENCY_SYMBOL,
        "today": sales.summary(db, today, today),
        "same_time_last_week": sales.summary(db, last_week, last_week, cutoff=now.time()),
        "hourly": sales.trends(db, today, today, "hour"),
        "recent_orders": sales.recent_orders(db, 12),
    }


@router.get("/sales/trends", tags=["Sales"])
def sales_trends(start: date | None = None, end: date | None = None,
                 granularity: str = Query("day", pattern="^(hour|day|week|month)$"),
                 category: str | None = None, region: str | None = None, db: Session = Depends(get_db)):
    start, end = _range(start, end)
    return sales.trends(db, start, end, granularity, category, region)


@router.get("/sales/categories", tags=["Sales"])
def sales_categories(start: date | None = None, end: date | None = None, region: str | None = None,
                     db: Session = Depends(get_db)):
    return sales.by_category(db, *_range(start, end), region=region)


@router.get("/sales/regions", tags=["Sales"])
def sales_regions(start: date | None = None, end: date | None = None, category: str | None = None,
                  db: Session = Depends(get_db)):
    return sales.by_region(db, *_range(start, end), category=category)


@router.get("/sales/filters", tags=["Sales"])
def sales_filters(db: Session = Depends(get_db)):
    return sales.filter_options(db)


@router.get("/products/top", tags=["Sales"])
def products_top(start: date | None = None, end: date | None = None, limit: int = Query(10, ge=1, le=500),
                 bottom: bool = False, category: str | None = None, region: str | None = None,
                 sort: str = Query("revenue", pattern="^(revenue|units)$"), db: Session = Depends(get_db)):
    """Best (or, with bottom=true, worst) selling products, ranked by revenue or units sold."""
    start, end = _range(start, end)
    return sales.top_products(db, start, end, limit, bottom, category, region, sort)


# --------------------------------------------------------------------------- segments
@router.get("/segments", tags=["Customer segments"])
def segments(db: Session = Depends(get_db)):
    metric = db.scalar(select(ModelMetric).where(ModelMetric.kind == "segmentation"))
    return {
        "currency": settings.CURRENCY_SYMBOL,
        "computed_at": metric.computed_at.isoformat(timespec="seconds") if metric else None,
        "evaluation": metric.payload if metric else None,     # K, silhouette score, elbow curve
        "segments": segment_summary(db),
    }


@router.get("/segments/customers", tags=["Customer segments"])
def segment_customers(segment: str | None = None, search: str | None = None,
                      limit: int = Query(50, ge=1, le=5000), db: Session = Depends(get_db)):
    """Customers with their RFM values and segment; filter by segment or search by name / e-mail."""
    stmt = (
        select(Customer, CustomerSegment)
        .join(CustomerSegment, CustomerSegment.customer_id == Customer.customer_id)
        .order_by(CustomerSegment.monetary.desc())
        .limit(limit)
    )
    if segment:
        stmt = stmt.where(CustomerSegment.segment_label == segment)
    if search:
        like = f"%{search.strip().lower()}%"
        stmt = stmt.where(or_(func.lower(Customer.email).like(like),
                              func.lower(Customer.first_name + " " + Customer.last_name).like(like)))
    return [
        {"customer_id": c.customer_id, "name": f"{c.first_name} {c.last_name}".strip(), "email": c.email,
         "region": c.region, "segment": s.segment_label, "recency_days": s.recency,
         "frequency": s.frequency, "monetary": float(s.monetary)}
        for c, s in db.execute(stmt)
    ]


# --------------------------------------------------------------------------- forecasts
@router.get("/forecast", tags=["Forecasts"])
def forecast_overview(db: Session = Depends(get_db)):
    """Every category with the selected model and both models' test errors."""
    metrics = db.scalars(select(ModelMetric).where(ModelMetric.kind == "forecast").order_by(ModelMetric.key)).all()
    return [
        {"category": m.key, "selected": m.payload["selected"], "models": m.payload["models"],
         "weeks_of_history": m.payload.get("weeks_of_history"), "note": m.payload.get("note"),
         "computed_at": m.computed_at.isoformat(timespec="seconds")}
        for m in metrics
    ]


@router.get("/forecast/{category}", tags=["Forecasts"])
def forecast_category(category: str, history_weeks: int = Query(52, ge=4, le=520), db: Session = Depends(get_db)):
    """Weekly history, the forecast with its 95% band, and the hold-out test of both models."""
    rows = db.scalars(select(Forecast).where(Forecast.category == category).order_by(Forecast.period)).all()
    if not rows:
        raise HTTPException(404, f"No forecast for category '{category}'. Run a retrain first.")
    metric = db.scalar(select(ModelMetric).where(ModelMetric.kind == "forecast", ModelMetric.key == category))
    weekly = weekly_sales(db)
    history = weekly[category].tail(history_weeks) if category in weekly else []
    return {
        "category": category, "currency": settings.CURRENCY_SYMBOL, "model": rows[0].model,
        "mape": float(rows[0].mape) if rows[0].mape is not None else None,
        "computed_at": rows[0].computed_at.isoformat(timespec="seconds"),
        "history": [{"period": idx.date().isoformat(), "revenue": round(float(v), 2)} for idx, v in history.items()]
        if len(history) else [],
        "forecast": [{"period": f.period.isoformat(), "predicted": float(f.predicted),
                      "lower": float(f.lower_bound), "upper": float(f.upper_bound)} for f in rows],
        "evaluation": metric.payload if metric else None,
    }
