"""One-time setup of the WooCommerce test store, done through its REST API.

    python -m scripts.setup_woocommerce_store --delivery-url http://localhost:8080

It (1) creates the demo product categories and products, with the same SKUs as the
seeded history, and (2) registers the "order created" and "order updated" webhooks
that push live orders to the RetailSense backend.

Needs WooCommerce API keys with Read/Write permission in .env. Safe to run twice:
products and webhooks that already exist are left alone.
"""
import argparse

from backend.config import settings
from integration.catalogue import CATALOGUE
from integration.woo_client import _pages, get_api

WEBHOOK_PATH = "/webhooks/woocommerce/order"


def _check(response, action: str) -> dict:
    if response.status_code not in (200, 201):
        raise SystemExit(f"Could not {action}: HTTP {response.status_code} {response.text[:300]}")
    return response.json()


def create_catalogue(api) -> None:
    categories = {c["name"].replace("&amp;", "&"): c["id"] for c in _pages(api, "products/categories")}
    for name in CATALOGUE:
        if name not in categories:
            categories[name] = _check(api.post("products/categories", {"name": name}), f"create category {name}")["id"]

    existing = {p.get("sku") for p in _pages(api, "products")}
    new = [
        {"name": name, "type": "simple", "sku": sku, "regular_price": f"{price:.2f}",
         "categories": [{"id": categories[category]}]}
        for category, items in CATALOGUE.items()
        for sku, name, price in items if sku not in existing
    ]
    for i in range(0, len(new), 50):                       # the batch endpoint takes up to 100 at once
        _check(api.post("products/batch", {"create": new[i:i + 50]}), "create products")
    print(f"Products: {len(new)} created, {len(existing & {s for items in CATALOGUE.values() for s, _, _ in items})} "
          f"already in the store.")


def create_webhooks(api, delivery_url: str) -> None:
    if not settings.WC_WEBHOOK_SECRET:
        raise SystemExit("Set WC_WEBHOOK_SECRET in .env first (any long random text).")
    url = delivery_url.rstrip("/") + WEBHOOK_PATH
    existing = {(w["topic"], w["delivery_url"]) for w in _pages(api, "webhooks")}
    for topic in ("order.created", "order.updated"):
        if (topic, url) in existing:
            print(f"Webhook {topic}: already registered.")
            continue
        _check(api.post("webhooks", {"name": f"RetailSense {topic}", "topic": topic, "delivery_url": url,
                                     "secret": settings.WC_WEBHOOK_SECRET, "status": "active"}),
               f"create webhook {topic}")
        print(f"Webhook {topic}: registered -> {url}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Create demo products and webhooks in the WooCommerce store")
    parser.add_argument("--delivery-url", default="http://localhost:8080",
                        help="address where the store can reach the RetailSense backend")
    parser.add_argument("--skip-products", action="store_true")
    parser.add_argument("--skip-webhooks", action="store_true")
    args = parser.parse_args()

    api = get_api()
    if not args.skip_products:
        create_catalogue(api)
    if not args.skip_webhooks:
        create_webhooks(api, args.delivery_url)


if __name__ == "__main__":
    main()
