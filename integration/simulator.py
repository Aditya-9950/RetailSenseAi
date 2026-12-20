"""Order simulator: keeps the store "live" by placing a new order every few seconds.

    python -m integration.simulator                 # places orders in the WooCommerce store
    python -m integration.simulator --target direct # no WooCommerce needed (see below)
    python -m integration.simulator --interval 2 --count 50

Two targets:

  woo     Creates real orders in the WooCommerce store through its REST API.
          WooCommerce then fires its order webhook to our backend - the full live path.
          Needs WC_URL / WC_CONSUMER_KEY / WC_CONSUMER_SECRET (read/write keys) in .env.

  direct  For development without a store: builds the same JSON WooCommerce would send,
          signs it with WC_WEBHOOK_SECRET exactly as WooCommerce does, and posts it to
          the backend's webhook endpoint.
"""
import argparse
import json
import random
import time
from datetime import datetime

import requests
from sqlalchemy import func, select

from backend.config import settings
from backend.database import SessionLocal
from backend.models import Customer
from backend.routers.webhooks import expected_signature
from integration.catalogue import FIRST_NAMES, LAST_NAMES, REGIONS, all_products

RETURNING_SHARE = 0.75   # share of simulated orders placed by existing customers


def random_billing(rng: random.Random) -> dict:
    """An existing customer most of the time, otherwise a brand-new one."""
    if rng.random() < RETURNING_SHARE:
        with SessionLocal() as db:
            customer = db.scalar(select(Customer).order_by(func.random()).limit(1))
        if customer and not customer.email.endswith("@guest.local"):
            return {"first_name": customer.first_name, "last_name": customer.last_name,
                    "email": customer.email, "city": customer.city,
                    "state": _state_code(customer.region), "country": "IN"}
    first, last = rng.choice(FIRST_NAMES), rng.choice(LAST_NAMES)
    state, city, _ = rng.choices(REGIONS, weights=[r[2] for r in REGIONS])[0]
    return {"first_name": first, "last_name": last, "city": city, "state": state, "country": "IN",
            "email": f"{first}.{last}{rng.randint(10000, 99999)}@example.com".lower()}


def _state_code(region_name: str) -> str:
    from etl.transform import INDIA_STATES
    return next((code for code, name in INDIA_STATES.items() if name == region_name), "MH")


def random_basket(rng: random.Random, products: list[dict]) -> list[tuple[dict, int]]:
    lines = rng.choices([1, 2, 3, 4], weights=[45, 30, 17, 8])[0]
    return [(p, rng.choices([1, 2, 3], weights=[72, 21, 7])[0]) for p in rng.sample(products, lines)]


# --------------------------------------------------------------------------- target: woo
def woo_products() -> list[dict]:
    """The store's catalogue, with the WooCommerce product ids needed to place orders."""
    from integration.woo_client import _pages, get_api
    products = [{"id": p["id"], "sku": p.get("sku"), "name": p["name"], "price": float(p.get("price") or 0)}
                for p in _pages(get_api(), "products", status="publish")]
    if not products:
        raise SystemExit("The WooCommerce store has no products. Run: python -m scripts.setup_woocommerce_store")
    return products


def place_woo_order(api, billing: dict, basket: list[tuple[dict, int]]) -> str:
    response = api.post("orders", {
        "payment_method": "cod", "payment_method_title": "Cash on delivery",
        "set_paid": True, "status": "processing",
        "billing": {**billing, "address_1": "Demo address", "postcode": "422608", "phone": "9000000000"},
        "line_items": [{"product_id": p["id"], "quantity": q} for p, q in basket],
    })
    if response.status_code not in (200, 201):
        raise RuntimeError(f"WooCommerce refused the order ({response.status_code}): {response.text[:200]}")
    return str(response.json()["id"])


# --------------------------------------------------------------------------- target: direct
def post_direct_order(backend: str, billing: dict, basket: list[tuple[dict, int]]) -> str:
    order_id = int(time.time() * 1000) % 2_000_000_000          # unique, like a new WooCommerce id
    payload = {
        "id": order_id, "status": "processing", "currency": "INR", "customer_id": 0,
        "date_created": datetime.now().isoformat(timespec="seconds"),
        "billing": billing,
        "line_items": [
            {"id": i, "name": p["name"], "product_id": 0, "variation_id": 0, "sku": p["sku"], "quantity": q,
             "price": p["price"], "subtotal": f"{p['price'] * q:.2f}", "total": f"{p['price'] * q:.2f}"}
            for i, (p, q) in enumerate(basket, 1)
        ],
    }
    payload["total"] = f"{sum(float(line['total']) for line in payload['line_items']):.2f}"
    body = json.dumps(payload).encode()
    response = requests.post(
        f"{backend}/webhooks/woocommerce/order", data=body, timeout=15,
        headers={"Content-Type": "application/json", "X-WC-Webhook-Topic": "order.created",
                 "X-WC-Webhook-Signature": expected_signature(body, settings.WC_WEBHOOK_SECRET)},
    )
    response.raise_for_status()
    return str(order_id)


# --------------------------------------------------------------------------- main loop
def main() -> None:
    parser = argparse.ArgumentParser(description="Place simulated live orders")
    parser.add_argument("--target", choices=["woo", "direct"],
                        default="woo" if settings.woo_configured else "direct")
    parser.add_argument("--interval", type=float, default=5, help="average seconds between orders (default 5)")
    parser.add_argument("--count", type=int, default=0, help="stop after this many orders (default: run until Ctrl+C)")
    parser.add_argument("--backend", default="http://localhost:8080", help="backend URL, for --target direct")
    parser.add_argument("--seed", type=int, default=None, help="random seed, for repeatable runs")
    args = parser.parse_args()
    rng = random.Random(args.seed)

    if args.target == "woo":
        from integration.woo_client import get_api
        api, products = get_api(), woo_products()
        print(f"Placing orders in the WooCommerce store at {settings.WC_URL} ({len(products)} products)")
    else:
        if not settings.WC_WEBHOOK_SECRET:
            raise SystemExit("Set WC_WEBHOOK_SECRET in .env first.")
        api, products = None, all_products()
        print(f"Posting signed order webhooks straight to {args.backend} (no WooCommerce store involved)")
    print("Press Ctrl+C to stop.\n")

    placed = 0
    try:
        while not args.count or placed < args.count:
            billing, basket = random_billing(rng), random_basket(rng, products)
            total = sum(p["price"] * q for p, q in basket)
            try:
                order_id = (place_woo_order(api, billing, basket) if api
                            else post_direct_order(args.backend, billing, basket))
                placed += 1
                print(f"{datetime.now():%H:%M:%S}  order {order_id:>11}  {billing['first_name']} {billing['last_name']:<10}"
                      f"  {len(basket)} item(s)  {settings.CURRENCY_SYMBOL}{total:,.0f}")
            except Exception as exc:
                print(f"{datetime.now():%H:%M:%S}  failed: {exc}")
            if not args.count or placed < args.count:
                time.sleep(rng.expovariate(1 / args.interval) if args.interval > 0 else 0)
    except KeyboardInterrupt:
        pass
    print(f"\nPlaced {placed} order(s).")


if __name__ == "__main__":
    main()
