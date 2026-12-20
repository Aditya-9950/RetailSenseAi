"""Background jobs (APScheduler) that keep segments, forecasts and store data fresh."""
import logging

from apscheduler.schedulers.background import BackgroundScheduler

from backend.config import settings
from backend.database import SessionLocal

log = logging.getLogger("retailsense.scheduler")


def _job(name: str, func) -> None:
    """Run one job with its own database session; a failure must never stop the scheduler."""
    try:
        with SessionLocal() as db:
            log.info("%s: %s", name, func(db))
    except Exception:
        log.exception("%s failed", name)


def segmentation_job() -> None:
    from ml.segmentation import run_segmentation
    _job("segmentation", run_segmentation)


def forecasting_job() -> None:
    from ml.forecasting import run_forecasting
    _job("forecasting", run_forecasting)


def resync_job() -> None:
    from integration.woo_client import sync_all
    _job("woocommerce resync", sync_all)


def start_scheduler() -> BackgroundScheduler:
    scheduler = BackgroundScheduler(job_defaults={"coalesce": True, "max_instances": 1})
    scheduler.add_job(segmentation_job, "interval", minutes=settings.SEGMENT_INTERVAL_MINUTES, id="segmentation")
    scheduler.add_job(forecasting_job, "cron", hour=settings.FORECAST_HOUR, minute=0, id="forecasting")
    if settings.woo_configured:
        # Safety net: fetches any order whose webhook was missed.
        scheduler.add_job(resync_job, "interval", minutes=settings.RESYNC_INTERVAL_MINUTES, id="resync")
    scheduler.start()
    return scheduler
