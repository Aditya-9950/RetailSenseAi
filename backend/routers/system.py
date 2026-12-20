"""Store connection, manual sync, manual retrain and system status."""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.auth import current_admin
from backend.config import settings
from backend.database import get_db
from backend.models import AppState, Customer, ModelMetric, Order, Product, WebhookEvent
from ml.forecasting import run_forecasting
from ml.segmentation import run_segmentation

router = APIRouter(tags=["System"], dependencies=[Depends(current_admin)])


@router.post("/sync/woocommerce")
def sync_woocommerce(full: bool = False, db: Session = Depends(get_db)):
    """Import products and orders through the WooCommerce REST API.

    The first call imports everything; later calls fetch only what changed (full=true forces everything).
    """
    from integration.woo_client import WooNotConfigured, sync_all
    try:
        return sync_all(db, full=full)
    except WooNotConfigured as exc:
        raise HTTPException(400, str(exc))
    except Exception as exc:
        raise HTTPException(502, f"Could not reach the WooCommerce store: {exc}")


@router.post("/models/retrain")
def retrain(segments: bool = True, forecasts: bool = True, db: Session = Depends(get_db)):
    """Recompute customer segments and/or retrain the forecasts now, without waiting for the scheduler."""
    result = {}
    if segments:
        result["segmentation"] = run_segmentation(db)
    if forecasts:
        result["forecasting"] = run_forecasting(db)
    return result


@router.get("/system/status")
def system_status(db: Session = Depends(get_db)):
    last_sync = db.get(AppState, "woo_last_sync")
    last_order = db.scalar(select(func.max(Order.order_date)))
    last_event = db.scalar(select(func.max(WebhookEvent.received_at)))
    models = {m.kind: m.computed_at for m in db.scalars(select(ModelMetric).order_by(ModelMetric.computed_at))}
    by_source = dict(db.execute(select(Order.source, func.count()).group_by(Order.source)).all())
    events = db.scalars(select(WebhookEvent).order_by(WebhookEvent.id.desc()).limit(15)).all()
    return {
        "store": {"name": settings.STORE_NAME, "url": settings.WC_URL or None,
                  "api_keys_set": settings.woo_configured,
                  "webhook_secret_set": bool(settings.WC_WEBHOOK_SECRET),
                  "last_sync": last_sync.value[:19] if last_sync else None},
        "data": {"orders": db.scalar(select(func.count()).select_from(Order)),
                 "customers": db.scalar(select(func.count()).select_from(Customer)),
                 "products": db.scalar(select(func.count()).select_from(Product)),
                 "orders_by_source": by_source,
                 "last_order": last_order.isoformat(timespec="seconds") if last_order else None},
        "models": {kind: when.isoformat(timespec="seconds") for kind, when in models.items()},
        "scheduler": {"enabled": settings.ENABLE_SCHEDULER,
                      "segmentation_every_minutes": settings.SEGMENT_INTERVAL_MINUTES,
                      "forecast_retrain_hour": settings.FORECAST_HOUR,
                      "woocommerce_resync_every_minutes": settings.RESYNC_INTERVAL_MINUTES},
        "webhooks": {"last_received": last_event.isoformat(timespec="seconds") if last_event else None,
                     "recent": [{"received_at": e.received_at.isoformat(timespec="seconds"), "topic": e.topic,
                                 "order_id": e.order_id, "outcome": e.outcome, "detail": e.detail}
                                for e in events]},
    }
