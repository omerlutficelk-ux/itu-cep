from __future__ import annotations

import logging
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from bs4 import BeautifulSoup, NavigableString, Tag

from app.services.grades import get_semesters_catalog, kepler_client
from app.services.itu_auth import NINOVA_SITE, get_stored_credentials, itu_session
from app.storage import store, utc_now_iso

log = logging.getLogger(__name__)

TR_TZ = timezone(timedelta(hours=3))

TR_MONTHS = {
    "ocak": 1,
    "şubat": 2,
    "subat": 2,
    "mart": 3,
    "nisan": 4,
    "mayıs": 5,
    "mayis": 5,
    "haziran": 6,
    "temmuz": 7,
    "ağustos": 8,
    "agustos": 8,
    "eylül": 9,
    "eylul": 9,
    "ekim": 10,
    "kasım": 11,
    "kasim": 11,
    "aralık": 12,
    "aralik": 12,
}

TR_DATE_RE = re.compile(
    r"(\d{1,2})\s+([A-Za-zÇĞİÖŞÜçğıöşü]+)\s+(20\d{2})(?:\s+(\d{1,2}):(\d{2}))?"
)


def _clean_txt(el: Tag | NavigableString | None) -> str:
    return " ".join(el.get_text(" ").split()) if el else ""


def _next_sibling_text(label_el: Tag) -> str:
    node = label_el.next_sibling
    while node is not None and isinstance(node, NavigableString) and not node.strip():
        node = node.next_sibling
    if isinstance(node, NavigableString):
        return " ".join(str(node).split()).lstrip(": ").strip()
    return ""


def parse_tr_datetime(text: str) -> str | None:
    m = TR_DATE_RE.search(text or "")
    if not m:
        return None
    day_s, month_s, year_s, hour_s, min_s = m.groups()
    m_key = month_s.replace("İ", "i").replace("I", "ı").lower()
    month = TR_MONTHS.get(m_key)
    if not month:
        return None
    try:
        dt = datetime(
            int(year_s),
            month,
            int(day_s),
            int(hour_s or 23),
            int(min_s or 59),
        )
        return dt.strftime("%Y-%m-%dT%H:%M")
    except ValueError:
        return None


def _format_final_locations(mekan_list: list[dict[str, Any]]) -> str:
    if not mekan_list:
        return ""
    by_building: dict[str, list[str]] = {}
    for m in mekan_list:
        bina = str(m.get("binaAdi") or "").strip()
        oda = str(m.get("derslikKodu") or "").strip()
        if not bina and not oda:
            continue
        rooms = by_building.setdefault(bina or "Derslik", [])
        if oda and oda not in rooms:
            rooms.append(oda)
    parts = []
    for bina, rooms in by_building.items():
        if rooms:
            parts.append(f"{bina} ({', '.join(rooms)})")
        else:
            parts.append(bina)
    return " • ".join(parts)


def _fetch_kepler_finals() -> list[dict[str, Any]]:
    catalog = get_semesters_catalog()
    if catalog:
        sem_id = catalog[0]["id"]
    else:
        sem_data = kepler_client._api_get("/api/ogrenci/DonemListesi/")
        sems = sem_data.get("ogrenciDonemListesi") or []
        if not sems:
            return []
        sem_id = max(sems, key=lambda d: int(d.get("akademikDonemId") or 0))["akademikDonemId"]

    data = kepler_client._api_get(f"/api/ogrenci/Takvim/FinalTakvimi?donemId={sem_id}", timeout=30)
    rows = data.get("finalBilgiList") or []
    finals: list[dict[str, Any]] = []

    for r in rows:
        crn = str(r.get("crn") or "").strip()
        code = " ".join(str(r.get("dersKodu") or "").split())
        title = str(r.get("dersAdiTR") or r.get("dersAdiEN") or code).strip()
        start_raw = str(r.get("baslangicTarihi") or "")[:16]  # YYYY-MM-DDTHH:MM
        end_raw = str(r.get("bitisTarihi") or "")[:16]
        if len(start_raw) < 10:
            continue

        date_part = start_raw[:10]
        t1 = start_raw[11:16] if len(start_raw) >= 16 else ""
        t2 = end_raw[11:16] if len(end_raw) >= 16 else ""
        time_label = f"{t1} - {t2}" if (t1 and t2) else t1
        loc = _format_final_locations(r.get("finalMekanList") or [])

        finals.append(
            {
                "id": f"final_{crn}_{date_part}",
                "kind": "final",
                "course": code,
                "title": f"{title} Final Sınavı",
                "date": date_part,
                "start_iso": start_raw if len(start_raw) == 16 else f"{date_part}T09:00",
                "time_label": time_label,
                "location": loc,
                "editable": False,
            }
        )
    return finals


def _fetch_ninova_homeworks() -> list[dict[str, Any]]:
    resp = itu_session.request_site(
        NINOVA_SITE,
        "GET",
        "/Kampus?1/Odevler",
        is_expired=lambda r: "/login.aspx" in r.url.lower(),
    )
    if not resp.ok:
        return []

    soup = BeautifulSoup(resp.text, "html.parser")
    table = soup.find(id=lambda x: bool(x) and "gvOdevListesi" in x)
    if not table:
        return []

    homeworks: list[dict[str, Any]] = []
    for td in table.select("tr > td"):
        link = td.select_one("h2 a")
        if not link:
            continue
        hw_title = _clean_txt(link)
        hw_href = link.get("href", "")

        labels: dict[str, str] = {}
        course_raw = ""
        for st in td.find_all("strong"):
            if "uyari" in (st.get("class") or []):
                continue
            key = _clean_txt(st).rstrip(" :").strip()
            if key.lower().startswith("ders"):
                a_course = st.find_next_sibling("a")
                course_raw = _clean_txt(a_course)
            else:
                labels[key] = _next_sibling_text(st)

        end_str = labels.get("Teslim Bitişi", "")
        end_iso = parse_tr_datetime(end_str)
        if not end_iso:
            continue

        counts = [_clean_txt(s) for s in td.select("strong.uyari")]
        req_files = int(counts[0]) if len(counts) > 0 and counts[0].isdigit() else 0
        up_files = int(counts[1]) if len(counts) > 1 and counts[1].isdigit() else 0

        course_code = course_raw.split(" - ", 1)[0].strip() if course_raw else ""
        if req_files > 0:
            status_note = f"✅ Teslim Edildi ({up_files}/{req_files})" if up_files >= req_files else f"⏳ Teslim Bekliyor ({up_files}/{req_files})"
        else:
            status_note = "Ninova Ödevi"

        date_part = end_iso[:10]
        time_part = end_iso[11:16]

        homeworks.append(
            {
                "id": f"hw_{re.sub(r'[^A-Za-z0-9]', '_', hw_href or hw_title)}",
                "kind": "homework",
                "course": course_code,
                "title": hw_title,
                "date": date_part,
                "start_iso": end_iso,
                "time_label": f"Son Teslim: {time_part}",
                "location": status_note,
                "submitted": bool(req_files > 0 and up_files >= req_files),
                "editable": False,
            }
        )
    return homeworks


def sync_calendar_sources() -> dict[str, Any]:
    if not get_stored_credentials():
        return {"ok": False, "error": "İTÜ hesap bilgileri henüz girilmedi."}

    prev = store.get("calendar_auto_cache", default={}) or {}
    finals = prev.get("finals") or []
    homeworks = prev.get("homeworks") or []
    errors: list[str] = []

    try:
        finals = _fetch_kepler_finals()
    except Exception as exc:
        log.warning("Kepler FinalTakvimi fetch error: %s", exc)
        errors.append(f"Final Takvimi: {exc}")

    try:
        homeworks = _fetch_ninova_homeworks()
    except Exception as exc:
        log.warning("Ninova Odevler fetch error: %s", exc)
        errors.append(f"Ninova Ödevler: {exc}")

    now_iso = utc_now_iso()
    cache_obj = {
        "last_checked": now_iso,
        "finals": finals,
        "homeworks": homeworks,
        "errors": errors,
    }
    store.set("calendar_auto_cache", cache_obj)
    return {
        "ok": len(errors) < 2,
        "finals_count": len(finals),
        "homeworks_count": len(homeworks),
        "last_checked": now_iso,
        "errors": errors,
    }


def list_custom_events() -> list[dict[str, Any]]:
    saved = store.get("calendar_custom_events", default=[])
    return saved if isinstance(saved, list) else []


def add_custom_event(
    *,
    title: str,
    date_str: str,
    time_str: str = "",
    kind: str = "midterm",
    course: str = "",
    location: str = "",
) -> dict[str, Any]:
    clean_title = title.strip()
    clean_date = date_str.strip()[:10]
    if not clean_title or not re.match(r"^\d{4}-\d{2}-\d{2}$", clean_date):
        raise ValueError("Geçerli bir başlık ve tarih girilmelidir.")

    clean_time = time_str.strip()[:5]
    if clean_time and not re.match(r"^\d{2}:\d{2}$", clean_time):
        clean_time = ""

    allowed_kinds = {"midterm", "homework", "custom"}
    use_kind = kind if kind in allowed_kinds else "custom"

    event = {
        "id": f"usr_{secrets.token_hex(6)}",
        "kind": use_kind,
        "course": course.strip().upper(),
        "title": clean_title,
        "date": clean_date,
        "start_iso": f"{clean_date}T{clean_time or '09:00'}",
        "time_label": clean_time if clean_time else "Tüm Gün",
        "location": location.strip(),
        "editable": True,
    }
    events = list_custom_events()
    events.append(event)
    store.set("calendar_custom_events", events)
    return event


def delete_custom_event(event_id: str) -> bool:
    events = list_custom_events()
    filtered = [e for e in events if e.get("id") != event_id]
    if len(filtered) == len(events):
        return False
    store.set("calendar_custom_events", filtered)
    return True


def get_combined_calendar() -> dict[str, Any]:
    auto = store.get("calendar_auto_cache", default={}) or {}
    finals = auto.get("finals") or []
    homeworks = auto.get("homeworks") or []
    customs = list_custom_events()

    combined = sorted(
        [*finals, *homeworks, *customs],
        key=lambda x: (x.get("start_iso") or x.get("date") or ""),
    )
    return {
        "last_checked": auto.get("last_checked"),
        "events": combined,
        "counts": {
            "finals": len(finals),
            "homeworks": len(homeworks),
            "custom": len(customs),
        },
    }
