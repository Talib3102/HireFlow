from __future__ import annotations

import hashlib
import hmac
import json
from datetime import datetime, timezone
from typing import Any, Optional

import httpx

from app.config import config
from app.crm_store import crm_store


def build_whatsapp_cloud_payload(phone: Optional[str], message: str) -> dict[str, Any]:
    """Ready-to-send Meta WhatsApp Cloud API payload preview."""
    digits = "".join(ch for ch in (phone or "919999999999") if ch.isdigit())
    return {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": digits,
        "type": "text",
        "text": {"preview_url": False, "body": message},
    }


def build_webhook_payload(event_type: str, record: dict[str, Any]) -> dict[str, Any]:
    phone = record.get("contact_phone") or record.get("phone")
    wa_msg = record.get("whatsapp_draft") or record.get("outreach_whatsapp") or ""
    return {
        "event": event_type,
        "source": "hireflow-ai-agent",
        "timestamp": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "data": record,
        "whatsapp_cloud_payload": build_whatsapp_cloud_payload(phone, wa_msg),
    }


async def dispatch_webhook(
    event_type: str,
    record: dict[str, Any],
    override_url: Optional[str] = None,
) -> dict[str, Any]:
    url = (override_url if override_url is not None else config.webhook_url).strip()
    payload = build_webhook_payload(event_type, record)
    now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()

    if not url:
        entry = {
            "timestamp": now,
            "event": event_type,
            "record_id": record.get("id"),
            "target_url": "(not configured — payload queued in CRM log)",
            "status": "skipped",
            "http_status": None,
            "error": None,
            "payload_preview": payload,
        }
        crm_store.log_webhook(entry)
        return entry

    if not (url.startswith("https://") or url.startswith("http://")):
        entry = {
            "timestamp": now,
            "event": event_type,
            "record_id": record.get("id"),
            "target_url": url,
            "status": "error",
            "http_status": None,
            "error": "Webhook URL must start with http:// or https://",
            "payload_preview": payload,
        }
        crm_store.log_webhook(entry)
        return entry

    raw_body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if config.webhook_secret:
        sig = hmac.new(config.webhook_secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
        headers["X-HireFlow-Signature"] = f"sha256={sig}"

    try:
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
            resp = await client.post(url, content=raw_body, headers=headers)
        ok = 200 <= resp.status_code < 300
        entry = {
            "timestamp": now,
            "event": event_type,
            "record_id": record.get("id"),
            "target_url": url,
            "status": "delivered" if ok else "failed",
            "http_status": resp.status_code,
            "error": None if ok else resp.text[:160],
            "payload_preview": payload,
        }
    except Exception as exc:
        entry = {
            "timestamp": now,
            "event": event_type,
            "record_id": record.get("id"),
            "target_url": url,
            "status": "error",
            "http_status": None,
            "error": f"{exc.__class__.__name__}: {str(exc)[:140]}",
            "payload_preview": payload,
        }

    crm_store.log_webhook(entry)
    return entry
