"""RetailSense AI backend.

    uvicorn backend.main:app --port 8080

Interactive API documentation (Swagger UI): http://localhost:8080/docs
"""
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy import func, select

from backend.auth import create_admin
from backend.config import settings
from backend.database import SessionLocal, init_db
from backend.models import AdminUser
from backend.routers import analytics, auth, reports, system, webhooks

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("retailsense")


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    with SessionLocal() as db:
        no_admin = not db.scalar(select(func.count()).select_from(AdminUser))
        if no_admin and settings.ADMIN_USERNAME and settings.ADMIN_PASSWORD:
            create_admin(db, settings.ADMIN_USERNAME, settings.ADMIN_PASSWORD)
            log.info("created first admin account '%s' from .env", settings.ADMIN_USERNAME)
        elif no_admin:
            log.warning("no admin account yet - run: python -m backend.create_admin")
    if settings.JWT_SECRET == "change-me-in-.env":
        log.warning("JWT_SECRET is the default value - set a long random one in .env")

    scheduler = None
    if settings.ENABLE_SCHEDULER:
        from backend.scheduler import start_scheduler
        scheduler = start_scheduler()
    yield
    if scheduler:
        scheduler.shutdown(wait=False)


app = FastAPI(
    title="RetailSense AI",
    description="Real-time sales analytics, customer segmentation, demand forecasting and reports "
                "for a WooCommerce store.",
    version="1.0.0",
    lifespan=lifespan,
)

app.include_router(auth.router)
app.include_router(webhooks.router)
app.include_router(analytics.router)
app.include_router(reports.router)
app.include_router(system.router)


@app.get("/health", tags=["System"])
def health():
    return {"status": "ok"}
