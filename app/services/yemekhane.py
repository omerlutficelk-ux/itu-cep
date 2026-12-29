from __future__ import annotations

import logging
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import requests
from bs4 import BeautifulSoup

from app.storage import store

log = logging.getLogger(__name__)

TR_TZ = timezone(timedelta(hours=3))

MENU_ENDPOINT = (
    "https://bidb.itu.edu.tr/ExternalPages/sks/yemek-menu-v2/uzerinde-calisilan/yemek-menu.aspx"
)
NUTRITION_ENDPOINT = (
    "https://bidb.itu.edu.tr/ExternalPages/sks/yemek-menu-v2/besin-degerleri.aspx"
)
ALLERGEN_ENDPOINT = (
    "https://bidb.itu.edu.tr/ExternalPages/sks/yemek-menu-v2/alerjen-detay.aspx"
)

MEAL_TYPES = {
    "ogle": "itu-ogle-yemegi-genel",
    "aksam": "itu-aksam-yemegi-genel",
}

CACHE_TTL_SECONDS = 3600  # 1 hour live cache, with DB fallback


def today_tr_str() -> str:
    return datetime.now(TR_TZ).strftime("%d.%m.%Y")


def normalize_date_str(date_str: str | None) -> str:
    """Accepts 'YYYY-MM-DD' or 'DD.MM.YYYY' or None -> returns 'DD.MM.YYYY'."""
    if not date_str:
        return today_tr_str()
    clean = date_str.strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}$", clean):
        y, m, d = clean.split("-")
        return f"{d}.{m}.{y}"
    if re.match(r"^\d{2}[.\-/]\d{2}[.\-/]\d{4}$", clean):
        parts = re.split(r"[.\-/]", clean)
        return f"{parts[0]}.{parts[1]}.{parts[2]}"
    return today_tr_str()


def to_iso_date(tr_date: str) -> str:
    parts = tr_date.split(".")
    if len(parts) == 3:
        return f"{parts[2]}-{parts[1]}-{parts[0]}"
    return datetime.now(TR_TZ).strftime("%Y-%m-%d")


def _fetch_single_meal(tr_date: str, meal_key: str) -> dict[str, Any]:
    tip = MEAL_TYPES[meal_key]
    url = f"{MENU_ENDPOINT}?tip={tip}&&value={tr_date}"
    resp = requests.get(
        url,
        headers={"User-Agent": "Mozilla/5.0"},
        timeout=12,
    )
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    title_el = soup.find(id="lbBaslik")
    title = " ".join(title_el.get_text(" ").split()) if title_el else ""

    items: list[dict[str, Any]] = []
    panel = soup.find(id="pnlYemekMenu")
    if panel:
        for tr in panel.select("table tr"):
            tds = tr.find_all("td")
            if len(tds) < 2:
                continue
            category = " ".join(tds[0].get_text(" ").split())
            food_link = tds[1].find("a", href=re.compile(r"besin-degerleri\.aspx\?yemek=\d+"))
            if food_link:
                dish_name = " ".join(food_link.get_text(" ").split())
                m_id = re.search(r"yemek=(\d+)", food_link.get("href", ""))
                food_id = m_id.group(1) if m_id else None
            else:
                dish_name = " ".join(tds[1].get_text(" ").split())
                food_id = None

            allergen_link = tds[1].find("a", href=re.compile(r"alerjen-detay\.aspx\?yemek=\d+"))
            has_allergen = allergen_link is not None

            if dish_name:
                items.append(
                    {
                        "category": category,
                        "name": dish_name,
                        "food_id": food_id,
                        "has_allergen": has_allergen,
                    }
                )

    return {
        "title": title or ("Öğle Yemeği" if meal_key == "ogle" else "Akşam Yemeği"),
        "meal": meal_key,
        "items": items,
        "available": len(items) > 0,
    }


def get_daily_menu(date_str: str | None = None, *, force_refresh: bool = False) -> dict[str, Any]:
    tr_date = normalize_date_str(date_str)
    cache_key = f"menu:{tr_date}"
    cached = store.get(cache_key)

    now_ts = time.time()
    if (
        not force_refresh
        and isinstance(cached, dict)
        and now_ts - float(cached.get("fetched_ts", 0)) < CACHE_TTL_SECONDS
    ):
        return cached

    try:
        ogle = _fetch_single_meal(tr_date, "ogle")
        aksam = _fetch_single_meal(tr_date, "aksam")
        result = {
            "date": tr_date,
            "iso_date": to_iso_date(tr_date),
            "ogle": ogle,
            "aksam": aksam,
            "fetched_ts": now_ts,
            "source": "live",
        }
        store.set(cache_key, result)
        return result
    except requests.RequestException as exc:
        log.warning("Failed to fetch cafeteria menu for %s: %s", tr_date, exc)
        if isinstance(cached, dict):
            return {**cached, "source": "cache"}
        return {
            "date": tr_date,
            "iso_date": to_iso_date(tr_date),
            "ogle": {"title": "Öğle Yemeği", "meal": "ogle", "items": [], "available": False},
            "aksam": {"title": "Akşam Yemeği", "meal": "aksam", "items": [], "available": False},
            "error": "İTÜ SKS yemekhane sayfasına şu an ulaşılamıyor.",
            "source": "error",
        }


def get_food_details(food_id: str) -> dict[str, Any]:
    if not food_id.isdigit():
        raise ValueError("Geçersiz yemek kodu.")
    cache_key = f"food:{food_id}"
    cached = store.get(cache_key)
    if isinstance(cached, dict):
        return cached

    nutrients: list[dict[str, str]] = []
    allergens: list[str] = []
    dish_name = ""

    resp_nut = requests.get(
        f"{NUTRITION_ENDPOINT}?yemek={food_id}",
        headers={"User-Agent": "Mozilla/5.0"},
        timeout=10,
    )
    if resp_nut.ok:
        soup = BeautifulSoup(resp_nut.text, "html.parser")
        h_el = soup.find(id="lblYemekAdi") or soup.find("strong")
        if h_el:
            dish_name = " ".join(h_el.get_text(" ").split())
        for td in soup.select(".nutritional-values__table td, table td"):
            val_span = td.find("span", class_="pull-right") or td.find("span")
            if val_span:
                raw_val = " ".join(val_span.get_text(" ").split())
                val_span_text = val_span.extract()
                label = " ".join(td.get_text(" ").split())
                # Round overly long decimals like "163,3152" -> "163,3"
                clean_val = raw_val
                try:
                    num = float(raw_val.replace(",", "."))
                    clean_val = f"{num:.1f}".replace(".0", "").replace(".", ",")
                except ValueError:
                    pass
                if label and clean_val:
                    nutrients.append({"label": label, "value": clean_val})

        # Prioritize Enerji (kcal), Protein, Karbonhidrat, Yağ at the top
        priority_order = ("enerji", "protein", "karbonhidrat", "yağ", "diyet lif")
        def _nut_rank(n: dict[str, str]) -> int:
            low = n["label"].lower()
            for idx, p in enumerate(priority_order):
                if low.startswith(p):
                    return idx
            return 99
        nutrients.sort(key=_nut_rank)

    resp_alg = requests.get(
        f"{ALLERGEN_ENDPOINT}?yemek={food_id}",
        headers={"User-Agent": "Mozilla/5.0"},
        timeout=10,
    )
    if resp_alg.ok:
        soup_a = BeautifulSoup(resp_alg.text, "html.parser")
        for li in soup_a.select(".allergen-detail__content li, ul li"):
            txt = " ".join(li.get_text(" ").split())
            if txt and txt not in allergens:
                allergens.append(txt)

    result = {
        "food_id": food_id,
        "name": dish_name,
        "nutrients": nutrients,
        "allergens": allergens,
    }
    if nutrients or allergens:
        store.set(cache_key, result)
    return result
