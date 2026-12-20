"""Application settings, read once from the .env file (see .env.example)."""
import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _bool(name: str, default: str) -> bool:
    return os.getenv(name, default).strip().lower() in ("1", "true", "yes", "on")


class Settings:
    # --- Database -----------------------------------------------------------
    DATABASE_URL = os.getenv(
        "DATABASE_URL", "postgresql+psycopg2://retailsense:retailsense@localhost:5432/retailsense"
    )

    # --- Admin login / JWT --------------------------------------------------
    JWT_SECRET = os.getenv("JWT_SECRET", "change-me-in-.env")
    JWT_ALGORITHM = "HS256"
    JWT_EXPIRE_MINUTES = int(os.getenv("JWT_EXPIRE_MINUTES", "60"))
    # Optional: first admin account, created at start-up if no admin exists yet.
    ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "")
    ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")

    # --- WooCommerce --------------------------------------------------------
    WC_URL = os.getenv("WC_URL", "").rstrip("/")
    WC_CONSUMER_KEY = os.getenv("WC_CONSUMER_KEY", "")
    WC_CONSUMER_SECRET = os.getenv("WC_CONSUMER_SECRET", "")
    WC_WEBHOOK_SECRET = os.getenv("WC_WEBHOOK_SECRET", "")
    WC_VERIFY_SSL = _bool("WC_VERIFY_SSL", "true")

    # --- Analytics / ML -----------------------------------------------------
    # Order statuses that count as a sale.
    VALID_ORDER_STATUSES = ("processing", "completed", "on-hold")
    FORECAST_HORIZON = int(os.getenv("FORECAST_HORIZON", "8"))      # weeks ahead
    FORECAST_HOLDOUT = int(os.getenv("FORECAST_HOLDOUT", "8"))      # weeks held out for testing
    CURRENCY_SYMBOL = os.getenv("CURRENCY_SYMBOL", "₹")
    STORE_NAME = os.getenv("STORE_NAME", "RetailSense Demo Store")

    # --- Scheduler ----------------------------------------------------------
    ENABLE_SCHEDULER = _bool("ENABLE_SCHEDULER", "true")
    SEGMENT_INTERVAL_MINUTES = int(os.getenv("SEGMENT_INTERVAL_MINUTES", "60"))
    FORECAST_HOUR = int(os.getenv("FORECAST_HOUR", "2"))            # nightly retrain, 24h clock
    RESYNC_INTERVAL_MINUTES = int(os.getenv("RESYNC_INTERVAL_MINUTES", "15"))

    # --- Files --------------------------------------------------------------
    REPORTS_DIR = Path(os.getenv("REPORTS_DIR", str(BASE_DIR / "generated_reports")))

    @property
    def woo_configured(self) -> bool:
        return bool(self.WC_URL and self.WC_CONSUMER_KEY and self.WC_CONSUMER_SECRET)


settings = Settings()
