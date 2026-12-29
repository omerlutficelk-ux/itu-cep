from __future__ import annotations

import base64
import json
import logging
from typing import Any

import requests
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from pywebpush import WebPushException, webpush

from app import config
from app.storage import store

log = logging.getLogger(__name__)


def _b64url_no_pad(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def get_or_create_vapid_keys() -> dict[str, str]:
    """
    Generate ECDSA P-256 VAPID keypair once and persist encrypted in storage.
    - public_key: uncompressed 65-byte EC point in base64url (for browser PushManager.subscribe)
    - private_key: raw 32-byte private value in base64url (accepted directly by pywebpush)
    """
    saved = store.get_encrypted("vapid_keys")
    if isinstance(saved, dict) and saved.get("public_key") and saved.get("private_key"):
        return saved

    priv = ec.generate_private_key(ec.SECP256R1())
    priv_num = priv.private_numbers().private_value
    priv_bytes = priv_num.to_bytes(32, byteorder="big")

    pub_bytes = priv.public_key().public_bytes(
        encoding=serialization.Encoding.X962,
        format=serialization.PublicFormat.UncompressedPoint,
    )

    keys = {
        "public_key": _b64url_no_pad(pub_bytes),
        "private_key": _b64url_no_pad(priv_bytes),
    }
    store.set_encrypted("vapid_keys", keys)
    log.info("Generated and persisted new VAPID keypair for Web Push.")
    return keys


def list_subscriptions() -> list[dict[str, Any]]:
    subs = store.get("push_subscriptions", default=[])
    return subs if isinstance(subs, list) else []


def save_subscription(subscription: dict[str, Any], device_label: str = "iPhone") -> int:
    endpoint = str(subscription.get("endpoint") or "").strip()
    keys = subscription.get("keys") or {}
    if not endpoint or not keys.get("p256dh") or not keys.get("auth"):
        raise ValueError("Geçersiz Web Push abonelik verisi.")

    subs = list_subscriptions()
    updated = False
    for item in subs:
        if item.get("endpoint") == endpoint:
            item["keys"] = keys
            item["device"] = device_label
            updated = True
            break
    if not updated:
        subs.append(
            {
                "endpoint": endpoint,
                "keys": keys,
                "device": device_label,
            }
        )
    store.set("push_subscriptions", subs)
    return len(subs)


def remove_subscription(endpoint: str) -> int:
    subs = [s for s in list_subscriptions() if s.get("endpoint") != endpoint]
    store.set("push_subscriptions", subs)
    return len(subs)


def send_notification(
    title: str,
    body: str,
    *,
    category: str = "system",
    url: str = "/",
    tag: str | None = None,
) -> dict[str, Any]:
    """
    Log notification and broadcast to all subscribed iOS PWA devices (+ optional ntfy topic).
    """
    store.log_notification(category=category, title=title, body=body, url=url)

    vapid = get_or_create_vapid_keys()
    subs = list_subscriptions()
    payload = json.dumps(
        {
            "title": title,
            "body": body,
            "url": url,
            "category": category,
            "tag": tag or f"{category}-{title}",
        },
        ensure_ascii=False,
    )

    sent = 0
    stale_endpoints: set[str] = set()
    errors: list[str] = []

    for sub in subs:
        try:
            webpush(
                subscription_info={"endpoint": sub["endpoint"], "keys": sub["keys"]},
                data=payload,
                vapid_private_key=vapid["private_key"],
                vapid_claims={"sub": config.VAPID_SUBJECT},
                ttl=86400,
            )
            sent += 1
        except WebPushException as exc:
            status = getattr(exc.response, "status_code", None)
            if status in (404, 410):
                stale_endpoints.add(sub["endpoint"])
            else:
                log.warning("WebPush delivery failed (%s): %s", status, exc)
                errors.append(str(exc))
        except Exception as exc:
            log.warning("Unexpected WebPush error: %s", exc)
            errors.append(str(exc))

    if stale_endpoints:
        cleaned = [s for s in subs if s.get("endpoint") not in stale_endpoints]
        store.set("push_subscriptions", cleaned)

    # Optional ntfy.sh backup channel if configured in settings
    extra_settings = store.get("extra_settings", default={}) or {}
    ntfy_topic = str(extra_settings.get("ntfy_topic") or "").strip()
    ntfy_sent = False
    if ntfy_topic:
        try:
            requests.post(
                f"https://ntfy.sh/{ntfy_topic}",
                data=body.encode("utf-8"),
                headers={
                    "Title": title.encode("utf-8"),
                    "Click": url if url.startswith("http") else "",
                },
                timeout=8,
            )
            ntfy_sent = True
        except requests.RequestException as exc:
            log.warning("ntfy fallback failed: %s", exc)

    return {
        "sent_webpush": sent,
        "total_subscribers": len(subs) - len(stale_endpoints),
        "ntfy_sent": ntfy_sent,
        "errors": errors,
    }
