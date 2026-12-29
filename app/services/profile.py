from __future__ import annotations

import base64
import logging
import re
from typing import Any

from bs4 import BeautifulSoup

from app.services.grades import kepler_client
from app.services.itu_auth import (
    KAMPUSKART_SITE,
    LOGIN_HOST,
    SiteTarget,
    get_stored_credentials,
    itu_session,
)
from app.storage import store, utc_now_iso

log = logging.getLogger(__name__)

PORTAL_SITE = SiteTarget(
    name="portal",
    base_url="https://portal.itu.edu.tr",
    login_url="https://portal.itu.edu.tr/apps/default.aspx",
    done_check=lambda u: u.startswith("https://portal.itu.edu.tr") and LOGIN_HOST not in u,
)


def _tr_lower(text: str) -> str:
    return text.replace("İ", "i").replace("I", "ı").lower()


def _is_logged_out_kk(resp) -> bool:
    u = resp.url.lower()
    return "/user/login" in u or "/auth/login" in u or LOGIN_HOST in u


def fetch_and_cache_profile(*, refresh_photo: bool = False) -> dict[str, Any]:
    """
    Fetches student identity/GPA from Kepler and live Yemekhane card balance (+ official ID photo)
    from KampüsKart, caching everything in RAM/DB for 0ms reads.
    """
    creds = get_stored_credentials()
    if not creds:
        return {"ok": False, "error": "İTÜ hesabı bağlı değil."}

    prev = store.get("student_profile", default={}) or {}
    profile: dict[str, Any] = {
        "full_name": prev.get("full_name", ""),
        "department": prev.get("department", ""),
        "faculty": prev.get("faculty", ""),
        "class_year": prev.get("class_year", ""),
        "gano": prev.get("gano", ""),
        "balance": prev.get("balance", ""),
        "pending_balance": prev.get("pending_balance", ""),
        "card_no": prev.get("card_no", ""),
        "has_photo": bool(store.get("student_photo")),
        "updated_at": utc_now_iso(),
    }

    # 1. Kepler Personal Info & GPA Summary
    try:
        kb = (kepler_client._api_get("/api/ogrenci/KisiselBilgiler/") or {}).get("kisiselBilgiler") or {}
        if kb.get("adSoyad"):
            profile["full_name"] = str(kb["adSoyad"]).strip()
        if kb.get("bolumAdiTR"):
            profile["department"] = str(kb["bolumAdiTR"]).strip()
        if kb.get("fakulteTR"):
            profile["faculty"] = str(kb["fakulteTR"]).strip()
    except Exception as exc:
        log.warning("Kepler KisiselBilgiler fetch warning: %s", exc)

    try:
        kd_list = (kepler_client._api_get("/api/ogrenci/KayitDurumu") or {}).get("kayitDurumuList") or []
        sem_stats_by_code: dict[str, dict[str, Any]] = {}
        latest_code = ""
        for prog in kd_list:
            for d in prog.get("kayitDurumuDonemList") or []:
                code = str(d.get("akademikDonemKodu") or "").strip()
                if not code:
                    continue
                yano = d.get("donemlikNotOrtalamasi")
                gano = d.get("genelNotOrtalamasi")
                kredi = d.get("verilenKredi")
                sinif = str(d.get("sinifSeviye") or "").strip()
                sem_stats_by_code[code] = {
                    "yano": f"{float(yano):.2f}" if isinstance(yano, (int, float)) else "",
                    "gano": f"{float(gano):.2f}" if isinstance(gano, (int, float)) else "",
                    "credit": f"{float(kredi):g}" if isinstance(kredi, (int, float)) else "",
                    "class_year": sinif,
                }
                if code > latest_code and gano is not None:
                    latest_code = code
                    profile["gano"] = f"{float(gano):.2f}" if isinstance(gano, (int, float)) else ""
                    if sinif:
                        profile["class_year"] = sinif
        if sem_stats_by_code:
            store.set("semester_gpa_map", sem_stats_by_code)
    except Exception as exc:
        log.warning("Kepler KayitDurumu fetch warning: %s", exc)

    # 2. KampüsKart Live Card Balance & Official Student Photo
    try:
        kk_resp = itu_session.request_site(
            KAMPUSKART_SITE,
            "GET",
            "/",
            is_expired=_is_logged_out_kk,
        )
        if kk_resp.ok:
            soup = BeautifulSoup(kk_resp.text, "html.parser")

            # Masked card number (e.g. KART NO 2******A)
            for el in soup.select(".card-header, span.text_red"):
                txt = " ".join(el.get_text(" ").split())
                if "kart no" in _tr_lower(txt):
                    m_no = re.search(r"KART\s*NO\s*[:.]?\s*([A-Za-z0-9*]+)", txt, re.I)
                    if m_no:
                        profile["card_no"] = m_no.group(1)
                        break

            # Balance table rows: [['YEMEKHANE BAKİYE:', '60,00 ₺'], ['BAKİYE BEKLEYEN:', '0,00 ₺']]
            for tr in soup.select("table tr"):
                cells = [" ".join(c.get_text(" ").split()) for c in tr.find_all(["th", "td"])]
                if len(cells) >= 2:
                    lbl = _tr_lower(cells[0])
                    val = cells[1].strip()
                    if "yemekhane" in lbl and "bakiye" in lbl:
                        profile["balance"] = val
                    elif "bekleyen" in lbl:
                        profile["pending_balance"] = val

            # Fetch photo once (or when refresh_photo=True)
            if refresh_photo or not store.get("student_photo"):
                photo_saved = False
                img_el = soup.find("img", src=lambda s: bool(s) and "/Sicil/Image" in s)
                if img_el and img_el.get("src"):
                    clean_src = str(img_el["src"]).strip().rstrip(")")
                    p_resp = itu_session.request_site(
                        KAMPUSKART_SITE, "GET", clean_src, is_expired=_is_logged_out_kk
                    )
                    ctype = p_resp.headers.get("Content-Type", "image/png")
                    if p_resp.ok and p_resp.content and "image" in ctype.lower():
                        store.set(
                            "student_photo",
                            {
                                "mime": ctype.split(";")[0].strip(),
                                "b64": base64.b64encode(p_resp.content).decode("ascii"),
                            },
                        )
                        photo_saved = True

                if not photo_saved:
                    # Fallback to Portal photo
                    pr = itu_session.request_site(PORTAL_SITE, "GET", "/apps/default.aspx")
                    p_soup = BeautifulSoup(pr.text, "html.parser")
                    p_img = p_soup.find("img", src=lambda s: bool(s) and "photo.aspx" in s)
                    if p_img and p_img.get("src"):
                        pr_img = itu_session.request_site(PORTAL_SITE, "GET", p_img["src"])
                        ctype = pr_img.headers.get("Content-Type", "image/jpeg")
                        if pr_img.ok and pr_img.content and "image" in ctype.lower():
                            store.set(
                                "student_photo",
                                {
                                    "mime": ctype.split(";")[0].strip(),
                                    "b64": base64.b64encode(pr_img.content).decode("ascii"),
                                },
                            )
                            photo_saved = True

                profile["has_photo"] = bool(store.get("student_photo"))
    except Exception as exc:
        log.warning("KampüsKart balance/photo fetch warning: %s", exc)

    store.set("student_profile", profile)
    return {"ok": True, "profile": profile}


def get_cached_profile() -> dict[str, Any]:
    saved = store.get("student_profile")
    if isinstance(saved, dict) and (saved.get("full_name") or saved.get("balance")):
        return {**saved, "has_photo": bool(store.get("student_photo"))}
    return {
        "full_name": "",
        "department": "",
        "faculty": "",
        "class_year": "",
        "gano": "",
        "balance": "",
        "pending_balance": "",
        "card_no": "",
        "has_photo": bool(store.get("student_photo")),
        "updated_at": None,
    }


def get_cached_photo_bytes() -> tuple[bytes, str] | None:
    saved = store.get("student_photo")
    if not isinstance(saved, dict) or not saved.get("b64"):
        return None
    try:
        raw = base64.b64decode(saved["b64"])
        return raw, saved.get("mime", "image/png")
    except Exception:
        return None
