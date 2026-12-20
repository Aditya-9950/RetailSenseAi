"""Receives WooCommerce order webhooks - the real-time entry point of the system.

WooCommerce signs every delivery: the X-WC-Webhook-Signature header holds
base64(HMAC-SHA256(request body, webhook secret)). We recompute it and refuse
anything that does not match, so nobody else can inject fake orders.
"""
import base64
import hashlib
import hmac
import json
import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.orm import Session

from backend.config import settings
from backend.database import get_db
from backend.models import WebhookEvent
from etl.transform import InvalidOrder, clean_order, upsert_order

router = APIRouter(prefix="/webhooks", tags=["WooCommerce webhook"])
log = logging.getLogger("retailsense.webhook")


def expected_signature(body: bytes, secret: str) -> str:
    return base64.b64encode(hmac.new(secret.encode(), body, hashlib.sha256).digest()).decode()


def _record(db: Session, topic: str, order_id: str, outcome: str, detail: str = "") -> None:
    db.add(WebhookEvent(topic=topic, order_id=order_id, outcome=outcome, detail=detail[:500]))
    db.commit()


def _category_lookup():
    """Ask the store for the category of a product we have not seen before (if API keys are set)."""
    if not settings.woo_configured:
        return None
    from integration.woo_client import get_api, lookup_category
    return lookup_category(get_api())


@router.post("/woocommerce/order")
async def woocommerce_order(request: Request, db: Session = Depends(get_db)):
    body = await request.body()
    topic = request.headers.get("X-WC-Webhook-Topic", "")
    signature = request.headers.get("X-WC-Webhook-Signature", "")
    # Database work is blocking, so it runs in a worker thread and keeps the server responsive.
    return await run_in_threadpool(_handle, body, topic, signature, db)


def _handle(body: bytes, topic: str, signature: str, db: Session) -> dict:
    # When a webhook is saved, WooCommerce sends an unsigned test ping ("webhook_id=12").
    # It carries no order, so we answer OK without storing anything.
    if not signature and body.startswith(b"webhook_id="):
        return {"status": "pong"}

    if not settings.WC_WEBHOOK_SECRET:
        raise HTTPException(503, "WC_WEBHOOK_SECRET is not set in .env")
    if not hmac.compare_digest(expected_signature(body, settings.WC_WEBHOOK_SECRET), signature):
        _record(db, topic, "", "rejected", "invalid signature")
        raise HTTPException(401, "Invalid webhook signature")

    try:
        raw = json.loads(body)
    except json.JSONDecodeError:
        _record(db, topic, "", "rejected", "body is not JSON")
        raise HTTPException(400, "Body is not valid JSON")
    order_id = str(raw.get("id", "")) if isinstance(raw, dict) else ""

    try:
        outcome = upsert_order(db, clean_order(raw), source="webhook", category_lookup=_category_lookup())
        db.commit()
    except InvalidOrder as exc:
        db.rollback()
        _record(db, topic, order_id, "rejected", str(exc))
        # 200 on purpose: the delivery itself worked, and WooCommerce disables a webhook
        # after repeated error responses. The rejection is kept in the webhook_events log.
        return {"status": "rejected", "reason": str(exc)}
    except Exception as exc:
        db.rollback()
        log.exception("could not store order %s", order_id)
        _record(db, topic, order_id, "error", repr(exc))
        raise HTTPException(500, "Order could not be stored")   # the catch-up sync will fetch it later

    _record(db, topic, order_id, outcome)
    return {"status": "ok", "order_id": order_id, "outcome": outcome}
