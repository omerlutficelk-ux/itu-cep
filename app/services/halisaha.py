from __future__ import annotations

import json
import logging
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote

from bs4 import BeautifulSoup

from app.services.itu_auth import KAMPUSKART_SITE, get_stored_credentials, itu_session
from app.services.push import send_notification
from app.storage import store, utc_now_iso

log = logging.getLogger(__name__)

TR_TZ = timezone(timedelta(hours=3))

DAY_NAMES_TR = [
    "Pazartesi",
    "Salı",
    "Çarşamba",
    "Perşembe",
    "Cuma",
    "Cumartesi",
    "Pazar",
]

ODEME_DIGER_PATH = "/SosyalTesis/OdemeDiger"
GET_SEANSLAR_PATH = "/SosyalTesis/GetSeanslar"
GET_ALINAN_SEANSLAR_PATH = "/SosyalTesis/GetAlinanSeanslar"
TARIH_ARALIGI_PATH = quote("/SosyalTesis/OdemeDigerTarihAraliği", safe="/")

# KampüsKart SosyalTesis IDs: ustId=1 (Halı Saha), faaliyetId=3 (Maslak / Ayazağa Halı Saha)
DEFAULT_UST_ID = 1
AYAZAGA_FAALIYET_ID = 3

TIME_HOUR_RE = re.compile(r"(\d{1,2})[:.](\d{2})")


def get_watch_config() -> dict[str, Any]:
    default_cfg = {
        "enabled": True,
        "days": [0, 1, 2, 3, 4],  # Hafta içi varsayılan
        "start_hour": 18,
        "end_hour": 23,
    }
    saved = store.get("halisaha_config")
    if isinstance(saved, dict):
        return {**default_cfg, **saved}
    return default_cfg


def save_watch_config(cfg: dict[str, Any]) -> dict[str, Any]:
    current = get_watch_config()
    days = [int(d) for d in cfg.get("days", current["days"]) if 0 <= int(d) <= 6]
    start_h = max(0, min(23, int(cfg.get("start_hour", current["start_hour"]))))
    end_h = max(1, min(24, int(cfg.get("end_hour", current["end_hour"]))))
    if end_h <= start_h:
        end_h = min(24, start_h + 1)

    updated = {
        "enabled": bool(cfg.get("enabled", current["enabled"])),
        "days": sorted(set(days)),
        "start_hour": start_h,
        "end_hour": end_h,
    }
    store.set("halisaha_config", updated)
    return updated


def _is_logged_out_kk(resp) -> bool:
    u = resp.url.lower()
    return "/user/login" in u or "/auth/login" in u or "girisv3.itu.edu.tr" in u


def _extract_page_params(html: str) -> tuple[str, int, str, str, set[str]]:
    """
    Extracts __RequestVerificationToken, Ayazağa/Maslak faaliyetId, minDate, maxDate, and disabled holidays
    from /SosyalTesis/OdemeDiger.
    """
    soup = BeautifulSoup(html, "html.parser")
    tok_input = soup.find("input", attrs={"name": "__RequestVerificationToken"})
    csrf_token = tok_input.get("value", "") if tok_input else ""

    faaliyet_id = AYAZAGA_FAALIYET_ID
    m_tesis = re.search(r"var\s+tesisler\s*=\s*(\[.*?\]);", html, re.S)
    if m_tesis:
        try:
            tesisler = json.loads(m_tesis.group(1))
            for t in tesisler:
                adi = str(t.get("ADI") or "").lower()
                if ("maslak" in adi or "ayazağa" in adi or "ayazaga" in adi) and (
                    "halı" in adi or "hali" in adi or "saha" in adi
                ):
                    faaliyet_id = int(float(t["ID"]))
                    break
        except Exception:
            pass

    now_iso = datetime.now(TR_TZ).strftime("%Y-%m-%d")
    max_default = (datetime.now(TR_TZ) + timedelta(days=12)).strftime("%Y-%m-%d")

    m_min = re.search(r'minDate\s*:\s*"(\d{4}-\d{2}-\d{2})"', html)
    m_max = re.search(r'maxDate\s*:\s*"(\d{4}-\d{2}-\d{2})"', html)
    min_date = m_min.group(1) if m_min else now_iso
    max_date = m_max.group(1) if m_max else max_default

    holidays: set[str] = set()
    m_tatil = re.search(r"var\s+tatiller\s*=\s*(\[.*?\]);", html, re.S)
    if m_tatil:
        try:
            holidays = {str(x) for x in json.loads(m_tatil.group(1))}
        except Exception:
            pass

    return csrf_token, faaliyet_id, min_date, max_date, holidays


def _iter_dates(min_iso: str, max_iso: str, holidays: set[str]) -> list[date]:
    try:
        d_start = date.fromisoformat(min_iso)
        d_end = date.fromisoformat(max_iso)
    except ValueError:
        today = datetime.now(TR_TZ).date()
        d_start, d_end = today, today + timedelta(days=10)

    today = datetime.now(TR_TZ).date()
    if d_start < today:
        d_start = today

    out: list[date] = []
    cur = d_start
    while cur <= d_end and len(out) < 21:
        if cur.isoformat() not in holidays:
            out.append(cur)
        cur += timedelta(days=1)
    return out


def _parse_start_hour(seans_adi: str) -> int:
    m = TIME_HOUR_RE.search(seans_adi)
    return int(m.group(1)) if m else 0


def _parse_any_tr_or_iso_date(raw: str) -> tuple[str, str, str]:
    txt = (raw or "").strip()
    dt_obj: date | None = None
    if re.match(r"^\d{2}\.\d{2}\.\d{4}$", txt):
        try:
            d_s, m_s, y_s = txt.split(".")
            dt_obj = date(int(y_s), int(m_s), int(d_s))
        except ValueError:
            dt_obj = None
    elif re.match(r"^\d{4}-\d{2}-\d{2}", txt):
        try:
            dt_obj = date.fromisoformat(txt[:10])
        except ValueError:
            dt_obj = None

    if dt_obj is None:
        return "", txt, ""
    return dt_obj.isoformat(), dt_obj.strftime("%d.%m.%Y"), DAY_NAMES_TR[dt_obj.weekday()]


def _fetch_booked_sessions(csrf_token: str, portal_url: str) -> list[dict[str, Any]] | None:
    try:
        resp = itu_session.http.post(
            f"{KAMPUSKART_SITE.base_url}{GET_ALINAN_SEANSLAR_PATH}",
            headers={
                "RequestVerificationToken": csrf_token,
                "X-Requested-With": "XMLHttpRequest",
                "Referer": portal_url,
            },
            timeout=12,
        )
        if not resp.ok:
            return None
        rows = resp.json()
        if not isinstance(rows, list):
            return None

        today_iso = datetime.now(TR_TZ).date().isoformat()
        booked: list[dict[str, Any]] = []
        for item in rows:
            if not isinstance(item, dict):
                continue
            category = str(item.get("UST_FAALIYET_ADI") or "Sosyal Tesis").strip()
            facility = str(item.get("FAALIYET_ADI") or category).strip()
            raw_time = str(item.get("SEANS_ADI") or "").strip()
            m_paren = re.search(r"\((\d{1,2}:\d{2}\s*-\s*\d{1,2}:\d{2})\)", raw_time)
            clean_time = m_paren.group(1) if m_paren else raw_time
            iso_d, tr_d, day_name = _parse_any_tr_or_iso_date(str(item.get("TARIH") or ""))
            is_past = bool(iso_d and iso_d < today_iso)
            booked.append(
                {
                    "category": category,
                    "facility": facility,
                    "time": clean_time,
                    "date": tr_d,
                    "iso_date": iso_d,
                    "day_name": day_name,
                    "start_hour": _parse_start_hour(clean_time),
                    "is_past": is_past,
                }
            )

        booked.sort(
            key=lambda x: (
                1 if x["is_past"] else 0,
                x["iso_date"] or "9999-99-99",
                x["start_hour"],
            )
        )
        return booked
    except Exception as exc:
        log.warning("GetAlinanSeanslar fetch warning: %s", exc)
        return None


def check_halisaha_and_notify(*, notify: bool = True) -> dict[str, Any]:
    """
    Polls KampüsKart's official /SosyalTesis/GetSeanslar endpoint for Maslak (Ayazağa) Halı Saha
    across all active booking dates, filters by preferred days & hours, and dispatches Push Notifications.
    """
    cfg = get_watch_config()
    if not get_stored_credentials():
        return {"ok": False, "error": "İTÜ hesap bilgileri henüz girilmedi."}

    try:
        page_resp = itu_session.request_site(
            KAMPUSKART_SITE,
            "GET",
            ODEME_DIGER_PATH,
            is_expired=_is_logged_out_kk,
        )
    except Exception as exc:
        log.warning("KampüsKart connection error: %s", exc)
        err_state = {"ok": False, "error": str(exc), "last_checked": utc_now_iso()}
        store.set("halisaha_status", err_state)
        return err_state

    csrf_token, faaliyet_id, min_date, max_date, holidays = _extract_page_params(page_resp.text)
    if not csrf_token:
        err_state = {
            "ok": False,
            "error": "KampüsKart rezervasyon doğrulama anahtarı (CSRF) alınamadı.",
            "last_checked": utc_now_iso(),
        }
        store.set("halisaha_status", err_state)
        return err_state

    # Also check dynamic date range endpoint if available
    try:
        range_resp = itu_session.http.get(
            f"{KAMPUSKART_SITE.base_url}{TARIH_ARALIGI_PATH}?ustId={DEFAULT_UST_ID}",
            headers={"X-Requested-With": "XMLHttpRequest"},
            timeout=10,
        )
        if range_resp.ok and "application/json" in range_resp.headers.get("Content-Type", ""):
            rj = range_resp.json()
            if rj.get("minDate"):
                min_date = str(rj["minDate"])[:10]
            if rj.get("maxDate"):
                max_date = str(rj["maxDate"])[:10]
    except Exception:
        pass

    dates_to_scan = _iter_dates(min_date, max_date, holidays)
    portal_direct_url = f"{KAMPUSKART_SITE.base_url}{ODEME_DIGER_PATH}"

    all_slots: list[dict[str, Any]] = []
    for d_obj in dates_to_scan:
        iso_d = d_obj.isoformat()
        tr_d = d_obj.strftime("%d.%m.%Y")
        day_name = DAY_NAMES_TR[d_obj.weekday()]

        try:
            s_resp = itu_session.http.post(
                f"{KAMPUSKART_SITE.base_url}{GET_SEANSLAR_PATH}",
                data={
                    "faaliyetId": str(faaliyet_id),
                    "tarih": iso_d,
                    "__RequestVerificationToken": csrf_token,
                },
                headers={
                    "X-Requested-With": "XMLHttpRequest",
                    "Referer": portal_direct_url,
                },
                timeout=12,
            )
            if not s_resp.ok:
                continue
            rows = s_resp.json()
            if not isinstance(rows, list):
                continue

            for item in rows:
                seans_id = item.get("ID")
                raw_seans = str(item.get("SEANS_ADI") or "").strip()
                m_paren = re.search(r"\((\d{1,2}:\d{2}\s*-\s*\d{1,2}:\d{2})\)", raw_seans)
                seans_adi = m_paren.group(1) if m_paren else raw_seans
                satildi = bool(item.get("SATILDI"))
                satilamaz = bool(item.get("SATILAMAZ"))
                fiyat = item.get("FIYAT")
                is_open = (not satildi) and (not satilamaz)
                start_h = _parse_start_hour(seans_adi)

                if satildi:
                    status_label = "Dolu"
                elif satilamaz:
                    status_label = "Satın Alınamaz"
                else:
                    status_label = "Alınabilir"

                price_str = f"{float(fiyat):.0f} TL" if isinstance(fiyat, (int, float)) else ""
                slot_key = f"{iso_d}_{seans_id or seans_adi}"

                all_slots.append(
                    {
                        "key": slot_key,
                        "seans_id": seans_id,
                        "date": tr_d,
                        "iso_date": iso_d,
                        "weekday": d_obj.weekday(),
                        "day_name": day_name,
                        "start_hour": start_h,
                        "time": seans_adi,
                        "price": price_str,
                        "available": is_open,
                        "sold": satildi,
                        "status_note": status_label,
                        "facility": "Maslak (Ayazağa) Halı Saha",
                        "url": portal_direct_url,
                    }
                )
        except Exception as exc:
            log.warning("GetSeanslar error on %s: %s", iso_d, exc)

    wanted_days = set(cfg["days"])
    start_h, end_h = cfg["start_hour"], cfg["end_hour"]

    matching_open = [
        s
        for s in all_slots
        if s["available"]
        and s["weekday"] in wanted_days
        and start_h <= s["start_hour"] < end_h
    ]

    all_open = [s for s in all_slots if s["available"]]

    prev_status = store.get("halisaha_status", default={}) or {}
    prev_max_date = str((prev_status.get("date_range") or {}).get("max") or "")

    booked_sessions = _fetch_booked_sessions(csrf_token, portal_direct_url)
    if booked_sessions is None:
        booked_sessions = list(prev_status.get("booked_sessions") or [])

    # Anti-spam tracking: only notify for newly opened slots not currently in notified_keys
    prev_notified = set(store.get("halisaha_notified_keys", default=[]) or [])
    currently_open_keys = {s["key"] for s in matching_open}
    newly_opened = [s for s in matching_open if s["key"] not in prev_notified]
    new_week_opened = bool(
        prev_max_date
        and max_date > prev_max_date
        and any(s["iso_date"] > prev_max_date for s in newly_opened)
    )

    if notify and cfg.get("enabled") and newly_opened:
        if len(newly_opened) == 1:
            s = newly_opened[0]
            price_part = f" ({s['price']})" if s.get("price") else ""
            title = "⚽ Gelecek Hafta Halı Saha Açıldı!" if new_week_opened else "⚽ Ayazağa Halı Saha Boşaldı!"
            body = f"{s['day_name']} ({s['date']}) saat {s['time']} seansı şu an alınabilir!{price_part}"
        else:
            preview = ", ".join(f"{s['day_name']} {s['time']}" for s in newly_opened[:3])
            extra = f" (+{len(newly_opened) - 3} seans daha)" if len(newly_opened) > 3 else ""
            if new_week_opened:
                title = f"⚽ Gelecek Hafta Halı Saha Açıldı! ({len(newly_opened)} Seans)"
            else:
                title = f"⚽ Ayazağa Halı Saha ({len(newly_opened)} Boş Seans!)"
            body = f"Alınabilir saatler: {preview}{extra}"

        send_notification(
            title,
            body,
            category="halisaha",
            url=portal_direct_url,
            tag=f"halisaha-{newly_opened[0]['key']}",
        )

    store.set("halisaha_notified_keys", sorted(currently_open_keys))

    result = {
        "ok": True,
        "last_checked": utc_now_iso(),
        "date_range": {"min": min_date, "max": max_date, "scanned_days": len(dates_to_scan)},
        "total_slots_seen": len(all_slots),
        "matching_open": matching_open,
        "all_open": all_open,
        "booked_sessions": booked_sessions,
        "newly_notified_count": len(newly_opened) if cfg.get("enabled") else 0,
        "portal_url": portal_direct_url,
    }
    store.set("halisaha_status", result)
    return result


def get_cached_halisaha() -> dict[str, Any]:
    saved = store.get("halisaha_status")
    if isinstance(saved, dict):
        return {"booked_sessions": [], **saved}
    return {
        "ok": True,
        "last_checked": None,
        "total_slots_seen": 0,
        "matching_open": [],
        "all_open": [],
        "booked_sessions": [],
        "portal_url": "https://kampuskart.itu.edu.tr/SosyalTesis/OdemeDiger",
    }
