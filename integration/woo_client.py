"""WooCommerce REST API client: bulk import of existing data and catch-up syncs.

Live orders arrive through the webhook (backend/routers/webhooks.py). This module is
used for the first import, and every few minutes afterwards to pick up any order whose
webhook was missed.

Run a manual import from the command line:
    python -m integration.woo_client
"""
import html
from datetime import datetime, timedelta
from typing import Iterator

from sqlalchemy import select
from sqlalchemy.orm import Session
from woocommerce import API

from backend.config import settings
from backend.models import AppState, Product
from etl.transform import InvalidOrder, clean_order, upsert_order

PAGE_SIZE = 100
LAST_SYNC_KEY = "woo_last_sync"


class WooNotConfigured(RuntimeError):
    pass


def get_api() -> API:
    if not settings.woo_configured:
        raise WooNotConfigured("Set WC_URL, WC_CONSUMER_KEY and WC_CONSUMER_SECRET in .env")
    return API(
        url=settings.WC_URL,
        consumer_key=settings.WC_CONSUMER_KEY,
        consumer_secret=settings.WC_CONSUMER_SECRET,
        version="wc/v3",
        timeout=30,
        verify_ssl=settings.WC_VERIFY_SSL,
        # The library signs requests with OAuth 1.0a on http:// (a local XAMPP store)
        # and uses HTTP Basic auth on https://, so both kinds of store work.
    )


def _pages(api: API, endpoint: str, **params) -> Iterator[dict]:
    """Yield every record of a paginated WooCommerce endpoint."""
    page = 1
    while True:
        response = api.get(endpoint, params={"per_page": PAGE_SIZE, "page": page, **params})
        if response.status_code != 200:
            raise RuntimeError(f"WooCommerce {endpoint} returned {response.status_code}: {response.text[:200]}")
        records = response.json()
        if not records:
            return
        yield from records
        if len(records) < PAGE_SIZE:
            return
        page += 1


def _category_of(product: dict) -> str:
    categories = product.get("categories") or []
    return html.unescape(categories[0]["name"]) if categories else "Uncategorised"


def sync_products(db: Session, api: API) -> int:
    """Copy the store's product catalogue (name, category, price) into our products table."""
    count = 0
    for p in _pages(api, "products"):
        sku = (p.get("sku") or "").strip() or f"WC-{p['id']}"
        product = db.scalar(select(Product).where(Product.sku == sku))
        if product is None:
            product = Product(sku=sku)
            db.add(product)
        product.woo_product_id = p["id"]
        product.name = html.unescape(p.get("name") or sku)
        product.category = _category_of(p)
        try:
            product.unit_price = float(p.get("price") or 0)
        except ValueError:
            product.unit_price = 0
        count += 1
    db.commit()
    return count


def lookup_category(api: API):
    """Returns a function that asks the store for the category of an unknown product."""
    def lookup(item: dict) -> str | None:
        if not item.get("woo_product_id"):
            return None
        try:
            response = api.get(f"products/{item['woo_product_id']}")
            if response.status_code == 200:
                product = response.json()
                if product.get("parent_id") and not product.get("categories"):   # a variation
                    product = api.get(f"products/{product['parent_id']}").json()
                return _category_of(product)
        except Exception:
            pass
        return None
    return lookup


def sync_orders(db: Session, api: API, modified_after: datetime | None = None) -> dict:
    """Import orders. With `modified_after`, only orders created or changed since then."""
    params = {"orderby": "date", "order": "asc"}
    if modified_after:
        params["modified_after"] = modified_after.isoformat(timespec="seconds")
    result = {"created": 0, "updated": 0, "rejected": 0}
    for i, raw in enumerate(_pages(api, "orders", **params), 1):
        try:
            outcome = upsert_order(db, clean_order(raw), source="sync", category_lookup=lookup_category(api))
            result[outcome] += 1
        except InvalidOrder:
            result["rejected"] += 1
        if i % 200 == 0:
            db.commit()
    db.commit()
    return result


def sync_all(db: Session, full: bool = False) -> dict:
    """Products first (so orders get the right category), then orders.

    The first run imports everything; later runs only fetch what changed since the last sync.
    """
    api = get_api()
    started = datetime.now()
    state = db.get(AppState, LAST_SYNC_KEY)
    since = None
    if state and not full:
        since = datetime.fromisoformat(state.value) - timedelta(minutes=5)   # small overlap, upserts are idempotent

    products = sync_products(db, api)
    orders = sync_orders(db, api, modified_after=since)

    if state is None:
        db.add(AppState(key=LAST_SYNC_KEY, value=started.isoformat()))
    else:
        state.value = started.isoformat()
    db.commit()
    return {"products": products, "orders": orders, "full_import": since is None,
            "synced_at": started.isoformat(timespec="seconds")}


if __name__ == "__main__":
    from backend.database import SessionLocal, init_db

    init_db()
    with SessionLocal() as session:
        print(sync_all(session, full=True))
