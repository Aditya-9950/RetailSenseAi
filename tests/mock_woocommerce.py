"""A small stand-in for a WooCommerce store, for tests and for trying the system without WordPress.

    uvicorn tests.mock_woocommerce:app --port 8090

It implements the parts of the WooCommerce REST API (v3) that RetailSense uses -
products, categories, orders, webhooks - and, like the real store, delivers a signed
webhook whenever an order is created. It is NOT WooCommerce: it keeps everything in
memory and ignores the API keys.
"""
import base64
import hashlib
import hmac
import json
import threading
from datetime import datetime

import requests
from fastapi import FastAPI, HTTPException, Request

app = FastAPI(title="Mock WooCommerce store")
API = "/wp-json/wc/v3"

state = {"products": {}, "categories": {}, "orders": {}, "webhooks": {}, "next_id": 100, "deliveries": []}


def _next_id() -> int:
    state["next_id"] += 1
    return state["next_id"]


def _page(records: list, request: Request) -> list:
    per_page = int(request.query_params.get("per_page", 10))
    page = int(request.query_params.get("page", 1))
    return records[(page - 1) * per_page: page * per_page]


def _deliver(topic: str, payload: dict) -> None:
    """Send the webhook the way WooCommerce does: JSON body + base64 HMAC-SHA256 signature header."""
    body = json.dumps(payload).encode()
    for hook in list(state["webhooks"].values()):
        if hook["topic"] != topic or hook["status"] != "active":
            continue
        signature = base64.b64encode(hmac.new(hook["secret"].encode(), body, hashlib.sha256).digest()).decode()
        headers = {"Content-Type": "application/json", "X-WC-Webhook-Topic": topic,
                   "X-WC-Webhook-Signature": signature, "X-WC-Webhook-Source": "http://mock-store/"}

        def send(url=hook["delivery_url"], headers=headers):
            try:
                r = requests.post(url, data=body, headers=headers, timeout=15)
                state["deliveries"].append({"topic": topic, "status": r.status_code})
            except Exception as exc:
                state["deliveries"].append({"topic": topic, "status": repr(exc)})

        threading.Thread(target=send, daemon=True).start()


# --------------------------------------------------------------------------- categories + products
@app.get(f"{API}/products/categories")
def list_categories(request: Request):
    return _page(list(state["categories"].values()), request)


@app.post(f"{API}/products/categories", status_code=201)
async def create_category(request: Request):
    data = await request.json()
    category = {"id": _next_id(), "name": data["name"].replace("&", "&amp;")}   # WooCommerce HTML-escapes names
    state["categories"][category["id"]] = category
    return category


def _make_product(data: dict) -> dict:
    price = data.get("regular_price", "0")
    product = {
        "id": _next_id(), "name": data["name"], "sku": data.get("sku", ""), "type": "simple",
        "status": "publish", "price": price, "regular_price": price, "parent_id": 0,
        "categories": [{"id": c["id"], "name": state["categories"][c["id"]]["name"]}
                       for c in data.get("categories", [])],
    }
    state["products"][product["id"]] = product
    return product


@app.get(f"{API}/products")
def list_products(request: Request):
    return _page(list(state["products"].values()), request)


@app.post(f"{API}/products/batch")
async def batch_products(request: Request):
    data = await request.json()
    return {"create": [_make_product(p) for p in data.get("create", [])]}


@app.get(f"{API}/products/{{product_id}}")
def get_product(product_id: int):
    if product_id not in state["products"]:
        raise HTTPException(404, "Invalid ID.")
    return state["products"][product_id]


# --------------------------------------------------------------------------- orders
@app.get(f"{API}/orders")
def list_orders(request: Request):
    orders = sorted(state["orders"].values(), key=lambda o: o["date_created"])
    after = request.query_params.get("modified_after")
    if after:
        orders = [o for o in orders if o["date_modified"] >= after[:19]]
    return _page(orders, request)


@app.post(f"{API}/orders", status_code=201)
async def create_order(request: Request):
    data = await request.json()
    now = datetime.now().isoformat(timespec="seconds")
    lines = []
    for i, line in enumerate(data.get("line_items", []), 1):
        product = state["products"].get(line["product_id"])
        if product is None:
            raise HTTPException(400, f"Invalid product ID {line['product_id']}")
        total = float(product["price"]) * line["quantity"]
        lines.append({"id": i, "name": product["name"], "product_id": product["id"], "variation_id": 0,
                      "quantity": line["quantity"], "sku": product["sku"], "price": float(product["price"]),
                      "subtotal": f"{total:.2f}", "total": f"{total:.2f}"})
    order = {
        "id": _next_id(), "status": data.get("status", "pending"), "currency": "INR",
        "date_created": now, "date_modified": now, "customer_id": 0,
        "billing": data.get("billing", {}), "line_items": lines,
        "total": f"{sum(float(line['total']) for line in lines):.2f}",
    }
    state["orders"][order["id"]] = order
    _deliver("order.created", order)
    return order


# --------------------------------------------------------------------------- webhooks
@app.get(f"{API}/webhooks")
def list_webhooks(request: Request):
    return _page([{k: v for k, v in w.items() if k != "secret"} for w in state["webhooks"].values()], request)


@app.post(f"{API}/webhooks", status_code=201)
async def create_webhook(request: Request):
    data = await request.json()
    hook = {"id": _next_id(), "name": data.get("name", ""), "topic": data["topic"],
            "delivery_url": data["delivery_url"], "secret": data.get("secret", ""),
            "status": data.get("status", "active")}
    state["webhooks"][hook["id"]] = hook
    return {k: v for k, v in hook.items() if k != "secret"}
