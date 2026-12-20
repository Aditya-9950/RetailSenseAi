"""Measure how fast the running system ingests orders and answers the dashboard.

Start the backend first (ideally on a copy of your database, because the benchmark adds
test orders whose ids start with "BENCH"):

    uvicorn backend.main:app --port 8080
    python experiments/benchmark_system.py --orders 500

It measures, end to end over HTTP:
  1. webhook ingestion   - signed order webhook -> signature check -> ETL -> PostgreSQL commit
  2. dashboard queries   - the API calls behind the Overview page
  3. report generation   - daily, weekly and monthly reports (figures + PDF + Excel)
  4. model retraining    - segmentation and forecasting on the whole database
Results are printed and saved to experiments/results/benchmark.json.
"""
import argparse
import json
import os
import platform
import random
import statistics
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))

import requests

from backend.config import settings
from backend.routers.webhooks import expected_signature
from integration.catalogue import FIRST_NAMES, LAST_NAMES, REGIONS, all_products

RESULTS = PROJECT / "experiments" / "results"


def stats(ms: list[float]) -> dict:
    ordered = sorted(ms)
    pick = lambda q: ordered[min(len(ordered) - 1, int(q * len(ordered)))]
    return {"n": len(ms), "mean_ms": round(statistics.mean(ms), 1), "p50_ms": round(pick(0.50), 1),
            "p95_ms": round(pick(0.95), 1), "max_ms": round(max(ms), 1)}


def timed(fn) -> tuple[float, object]:
    started = time.perf_counter()
    result = fn()
    return (time.perf_counter() - started) * 1000, result


def make_order(i: int, rng: random.Random, products: list[dict]) -> dict:
    first, last = rng.choice(FIRST_NAMES), rng.choice(LAST_NAMES)
    state, city, _ = rng.choice(REGIONS)
    basket = rng.sample(products, rng.choice([1, 2, 3, 4]))
    return {
        "id": f"BENCH{i:06d}", "status": "processing", "date_created": datetime.now().isoformat(timespec="seconds"),
        "billing": {"first_name": first, "last_name": last, "city": city, "state": state, "country": "IN",
                    "email": f"bench.{first}.{last}.{rng.randint(1, 400)}@example.com".lower()},
        "line_items": [{"sku": p["sku"], "name": p["name"], "quantity": 1, "price": p["price"],
                        "total": f"{p['price']:.2f}"} for p in basket],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark a running RetailSense backend")
    parser.add_argument("--backend", default="http://localhost:8080")
    parser.add_argument("--orders", type=int, default=500)
    parser.add_argument("--username", default=settings.ADMIN_USERNAME or "admin")
    parser.add_argument("--password", default=settings.ADMIN_PASSWORD)
    args = parser.parse_args()
    api, rng, products = args.backend.rstrip("/"), random.Random(7), all_products()
    http = requests.Session()

    token = http.post(f"{api}/auth/login", data={"username": args.username, "password": args.password},
                      timeout=30).json()["access_token"]
    auth = {"Authorization": f"Bearer {token}"}
    status = http.get(f"{api}/system/status", headers=auth, timeout=30).json()
    out = {"environment": {"cpus": os.cpu_count(), "platform": platform.platform(),
                           "python": platform.python_version(),
                           "orders_in_database": status["data"]["orders"],
                           "customers_in_database": status["data"]["customers"]}}
    print(f"Database: {out['environment']['orders_in_database']:,} orders, "
          f"{out['environment']['customers_in_database']:,} customers")

    # 1. webhook ingestion, one order after another (each call returns once the order is committed)
    latencies, started = [], time.perf_counter()
    for i in range(args.orders):
        body = json.dumps(make_order(i, rng, products)).encode()
        ms, response = timed(lambda: http.post(
            f"{api}/webhooks/woocommerce/order", data=body, timeout=30,
            headers={"Content-Type": "application/json", "X-WC-Webhook-Topic": "order.created",
                     "X-WC-Webhook-Signature": expected_signature(body, settings.WC_WEBHOOK_SECRET)}))
        response.raise_for_status()
        latencies.append(ms)
    elapsed = time.perf_counter() - started
    out["webhook_ingestion"] = {**stats(latencies), "orders_per_second": round(args.orders / elapsed, 1)}

    # Same order delivered again: must update, not duplicate.
    body = json.dumps(make_order(0, random.Random(7), products)).encode()
    again = http.post(f"{api}/webhooks/woocommerce/order", data=body, timeout=30,
                      headers={"Content-Type": "application/json",
                               "X-WC-Webhook-Signature": expected_signature(body, settings.WC_WEBHOOK_SECRET)})
    out["webhook_ingestion"]["duplicate_delivery_outcome"] = again.json().get("outcome")
    # Forged signature: must be refused.
    out["webhook_ingestion"]["forged_signature_status"] = http.post(
        f"{api}/webhooks/woocommerce/order", data=body, timeout=30,
        headers={"Content-Type": "application/json", "X-WC-Webhook-Signature": "forged"}).status_code

    # 2. dashboard queries
    today = date.today()
    month_ago = (today - timedelta(days=29)).isoformat()
    queries = {
        "Today, live (KPIs, hourly chart, latest orders)": ("/sales/today", {}),
        "KPIs for the last 30 days": ("/sales/summary", {}),
        "Daily revenue trend, 30 days": ("/sales/trends", {"start": month_ago}),
        "Top 10 products, 30 days": ("/products/top", {"start": month_ago}),
        "Customer segments": ("/segments", {}),
    }
    out["dashboard_queries"] = {}
    for label, (path, params) in queries.items():
        http.get(f"{api}{path}", params=params, headers=auth, timeout=60)          # warm-up
        runs = [timed(lambda: http.get(f"{api}{path}", params=params, headers=auth, timeout=60))[0]
                for _ in range(20)]
        out["dashboard_queries"][label] = stats(runs)

    # 3. report generation (computes the figures, draws the charts, writes PDF and Excel)
    out["report_generation"] = {}
    for kind, day in (("daily", today - timedelta(days=1)), ("weekly", today - timedelta(days=7)),
                      ("monthly", (today.replace(day=1) - timedelta(days=1)))):
        runs = []
        for _ in range(3):
            ms, response = timed(lambda: http.post(f"{api}/reports", headers=auth, timeout=300,
                                                   json={"report_type": kind, "date": day.isoformat()}))
            response.raise_for_status()
            runs.append(ms)
        out["report_generation"][kind] = stats(runs)

    # 4. model retraining
    seg_ms, seg = timed(lambda: http.post(f"{api}/models/retrain", params={"forecasts": False},
                                          headers=auth, timeout=900).json())
    fc_ms, fc = timed(lambda: http.post(f"{api}/models/retrain", params={"segments": False},
                                        headers=auth, timeout=900).json())
    out["retraining"] = {
        "segmentation_seconds": round(seg_ms / 1000, 2), "segmentation_k": seg["segmentation"].get("k"),
        "forecasting_seconds": round(fc_ms / 1000, 2),
        "forecast_series": len(fc["forecasting"].get("categories", {})),
    }

    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / "benchmark.json").write_text(json.dumps(out, indent=2))
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
