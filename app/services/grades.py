from __future__ import annotations

import base64
import json
import logging
import re
import time
from typing import Any

from bs4 import BeautifulSoup

from app.services.itu_auth import (
    ITULoginError,
    KEPLER_SITE,
    NINOVA_SITE,
    get_stored_credentials,
    itu_session,
)
from app.services.push import send_notification
from app.storage import store, utc_now_iso

log = logging.getLogger(__name__)


def _norm_key_text(s: str) -> str:
    return " ".join(s.replace("İ", "i").replace("I", "ı").lower().split())


def _is_meaningful_grade(val: Any) -> bool:
    if val is None:
        return False
    txt = str(val).strip()
    if not txt:
        return False
    if txt.lower() in ("-", "--", "null", "none", "girilmedi", "açıklanmadı", "aciklanmadi", "na", "n/a"):
        return False
    return True


def _parse_optional_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    txt = str(val).strip().replace(",", ".")
    if not txt:
        return None
    try:
        return float(txt)
    except ValueError:
        return None


def _format_num(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return f"{float(val):.2f}".rstrip("0").rstrip(".")
    txt = str(val).strip()
    fval = _parse_optional_float(txt)
    if fval is not None and re.match(r"^[+-]?\d+(?:[.,]\d+)?$", txt):
        return f"{fval:.2f}".rstrip("0").rstrip(".")
    return txt


def _grades_equal(a: Any, b: Any) -> bool:
    sa = str(a if a is not None else "").strip()
    sb = str(b if b is not None else "").strip()
    if sa == sb:
        return True
    fa = _parse_optional_float(sa)
    fb = _parse_optional_float(sb)
    if fa is not None and fb is not None:
        return abs(fa - fb) < 0.051
    return _norm_key_text(sa) == _norm_key_text(sb)


class KeplerGradesClient:
    """Fetches official OBS (obs.itu.edu.tr / Kepler) in-term exam/homework & letter grades."""

    def __init__(self) -> None:
        self._jwt: str = ""
        self._jwt_exp: float = 0.0

    def _decode_exp(self, token: str) -> float:
        try:
            parts = token.split(".")
            if len(parts) < 2:
                return time.time() + 1800
            padded = parts[1] + "=" * (-len(parts[1]) % 4)
            claims = json.loads(base64.urlsafe_b64decode(padded))
            return float(claims.get("exp", time.time() + 1800))
        except Exception:
            return time.time() + 1800

    @staticmethod
    def _is_valid_jwt_text(raw: str) -> bool:
        tok = (raw or "").strip().strip('"')
        return bool(tok) and "<" not in tok and " " not in tok and tok.count(".") == 2

    def _get_jwt(self, *, force: bool = False) -> str:
        if not force and self._jwt and time.time() < self._jwt_exp - 300:
            return self._jwt

        if force:
            self._jwt = ""
            self._jwt_exp = 0.0
            itu_session.mark_expired(KEPLER_SITE)

        resp = itu_session.request_site(
            KEPLER_SITE,
            "GET",
            "/ogrenci/auth/jwt",
            is_expired=lambda r: r.status_code in (401, 403)
            or "/auth/login" in r.url.lower()
            or not self._is_valid_jwt_text(r.text),
        )
        token = resp.text.strip().strip('"')
        if not resp.ok or not self._is_valid_jwt_text(token):
            log.warning(
                "Kepler JWT invalid after site re-login (status=%s, url=%s); forcing full SSO reset...",
                resp.status_code,
                resp.url,
            )
            itu_session.mark_expired(KEPLER_SITE, include_sso=True)
            itu_session.ensure_login(KEPLER_SITE, force=True)
            resp = itu_session.http.get("https://obs.itu.edu.tr/ogrenci/auth/jwt", timeout=20)
            token = resp.text.strip().strip('"')
            if not resp.ok or not self._is_valid_jwt_text(token):
                self._jwt = ""
                self._jwt_exp = 0.0
                raise ITULoginError("ÖBS (Kepler) oturum anahtarı (JWT) alınamadı.")

        self._jwt = token
        self._jwt_exp = self._decode_exp(token)
        return self._jwt

    def _api_get(self, path: str, *, timeout: int = 20) -> dict[str, Any]:
        jwt = self._get_jwt()
        url = f"https://obs.itu.edu.tr{path}"
        headers = {"Authorization": f"Bearer {jwt}", "Accept": "application/json"}

        try:
            resp = itu_session.http.get(url, headers=headers, timeout=timeout)
        except Exception:
            time.sleep(1.0)
            resp = itu_session.http.get(url, headers=headers, timeout=timeout)

        ctype = (resp.headers.get("Content-Type") or "").lower()
        if resp.status_code in (401, 403) or "html" in ctype or "/auth/login" in resp.url.lower():
            jwt = self._get_jwt(force=True)
            headers["Authorization"] = f"Bearer {jwt}"
            resp = itu_session.http.get(url, headers=headers, timeout=timeout)

        resp.raise_for_status()
        return resp.json()

    def fetch_current_semester_grades(self) -> dict[str, Any]:
        sem_data = self._api_get("/api/ogrenci/DonemListesi/")
        semesters = sem_data.get("ogrenciDonemListesi") or []
        if not semesters:
            return {"semester_name": "", "courses": []}

        # Highest akademikDonemId is the active/current semester
        sorted_sems = sorted(semesters, key=lambda d: int(d.get("akademikDonemId") or 0), reverse=True)
        current_sem = sorted_sems[0]
        sem_id = current_sem["akademikDonemId"]
        sem_name = current_sem.get("akademikDonemAdi") or current_sem.get("donemKodu") or str(sem_id)

        # Cache full semester catalog for past-semester browsing
        gpa_map = store.get("semester_gpa_map", default={}) or {}
        sem_catalog = []
        for idx, s in enumerate(sorted_sems):
            sid = int(s.get("akademikDonemId") or 0)
            scode = str(s.get("donemKodu") or "").strip()
            raw_label = str(s.get("akademikDonemAdi") or scode).replace(" - ", " ").replace(" Dönemi", "").strip()
            stats = gpa_map.get(scode, {})
            sem_catalog.append(
                {
                    "id": sid,
                    "code": scode,
                    "name": raw_label,
                    "is_current": idx == 0,
                    "yano": stats.get("yano", ""),
                    "gano": stats.get("gano", ""),
                    "credit": stats.get("credit", ""),
                    "class_year": stats.get("class_year", ""),
                }
            )
        store.set("semesters_catalog", sem_catalog)

        reg_data = self._api_get(f"/api/ogrenci/sinif/KayitliSinifListesi/{sem_id}")
        reg_courses = reg_data.get("kayitSinifResultList") or []

        letter_map: dict[str, str] = {}
        letter_fetch_failed = False
        partial_warnings: list[str] = []
        try:
            letter_data = self._api_get(f"/api/ogrenci/Sinif/SinifHarfNotuListesi/{sem_id}")
            for row in letter_data.get("sinifHarfNotuResultList") or []:
                crn = str(row.get("crn") or "").strip()
                harf = str(row.get("harfNotu") or "").strip()
                if crn and _is_meaningful_grade(harf):
                    letter_map[crn] = harf
        except Exception as exc:
            letter_fetch_failed = True
            partial_warnings.append(f"Harf notları geçici olarak okunamadı: {exc}")
            log.warning("Could not fetch Kepler letter grades: %s", exc)

        courses_out: list[dict[str, Any]] = []
        for c in reg_courses:
            sinif_id = c.get("sinifId")
            crn = str(c.get("crn") or "").strip()
            brans = str(c.get("bransKodu") or "").strip()
            dkod = str(c.get("dersKodu") or c.get("dersNo") or "").strip()
            if brans and dkod and not dkod.upper().startswith(brans.upper()):
                code = f"{brans} {dkod}"
            else:
                code = dkod or brans
            name = str(c.get("dersAdiTR") or c.get("dersAdiEN") or code).strip()

            assessments: list[dict[str, Any]] = []
            obs_fetch_failed = False
            if sinif_id:
                try:
                    in_term = self._api_get(f"/api/ogrenci/Sinif/SinifDonemIciNotListesi/{sinif_id}")
                    for item in in_term.get("sinifDonemIciNotListesi") or []:
                        label = str(item.get("degerlendirmeOlcutuAdi") or "Değerlendirme").strip()
                        score = item.get("not")
                        assessments.append(
                            {
                                "name": label,
                                "grade": _format_num(score) if _is_meaningful_grade(score) else "",
                                "has_grade": _is_meaningful_grade(score),
                                "weight": _format_num(item.get("degerlendirmeKatkisi")),
                                "average": _format_num(item.get("ortalama")),
                                "std_dev": _format_num(item.get("standartSapma")),
                                "rank": item.get("sinifSirasi"),
                                "student_count": item.get("ogrenciSayisi"),
                                "note": str(item.get("aciklama") or "").strip(),
                                "source": "ÖBS",
                            }
                        )
                except Exception as exc:
                    obs_fetch_failed = True
                    partial_warnings.append(f"{code} dönem içi not hatası: {exc}")
                    log.warning("Could not fetch in-term grades for %s (%s): %s", code, sinif_id, exc)

            courses_out.append(
                {
                    "sinif_id": sinif_id,
                    "crn": crn,
                    "code": code,
                    "title": name,
                    "letter_grade": letter_map.get(crn, ""),
                    "obs_items": assessments,
                    "obs_fetch_failed": obs_fetch_failed,
                    "ninova_items": [],
                }
            )

        return {
            "semester_id": sem_id,
            "semester_name": sem_name,
            "courses": courses_out,
            "letter_fetch_failed": letter_fetch_failed,
            "warnings": partial_warnings,
        }


def fetch_ninova_grades() -> list[dict[str, Any]]:
    """Fetches per-class grades from Ninova (/Kampus1 -> /Sinif/{c}/Notlar)."""
    resp = itu_session.request_site(
        NINOVA_SITE,
        "GET",
        "/Kampus1",
        is_expired=lambda r: "/login.aspx" in r.url.lower(),
    )
    if not resp.ok:
        return []

    soup = BeautifulSoup(resp.text, "html.parser")
    ninova_courses: list[dict[str, Any]] = []

    for li in soup.select("div.menuErisimAgaci > ul > li"):
        code_el = li.find("strong")
        code = " ".join(code_el.get_text(" ").split()) if code_el else ""
        for a in li.select("ul a[href^='/Sinif/']"):
            label = " ".join(a.get_text(" ").split())
            m_crn = re.search(r"CRN:\s*(\d+)", label)
            crn = m_crn.group(1) if m_crn else ""
            m_path = re.search(r"/Sinif/\d+\.\d+", a.get("href", ""))
            if not m_path:
                continue
            c_path = m_path.group(0)

            r_grades = itu_session.request_site(
                NINOVA_SITE,
                "GET",
                f"{c_path}/Notlar",
                is_expired=lambda r: "/login.aspx" in r.url.lower(),
            )
            if not r_grades.ok:
                continue

            g_soup = BeautifulSoup(r_grades.text, "html.parser")
            content = g_soup.select_one("div.orta > div.ic") or g_soup.select_one("div.orta") or g_soup
            table = content.select_one("table.data")
            items: list[dict[str, Any]] = []
            if table:
                for tr in table.find_all("tr"):
                    cells = [" ".join(td.get_text(" ").split()) for td in tr.find_all("td")]
                    if len(cells) >= 2 and cells[0]:
                        item_name, grade_val = cells[0], cells[1]
                        desc = cells[2] if len(cells) > 2 else ""
                        is_summary = "ağırlıklı ortalama" in item_name.lower() or "ortalama" == item_name.lower()
                        items.append(
                            {
                                "name": item_name,
                                "grade": grade_val if _is_meaningful_grade(grade_val) else "",
                                "has_grade": _is_meaningful_grade(grade_val),
                                "description": desc,
                                "is_summary": is_summary,
                                "source": "Ninova",
                            }
                        )

            ninova_courses.append(
                {
                    "code": code,
                    "crn": crn,
                    "path": c_path,
                    "items": items,
                }
            )

    return ninova_courses


kepler_client = KeplerGradesClient()


def _course_key(c: dict[str, Any]) -> str:
    return str(c.get("crn") or re.sub(r"\s+", "", str(c.get("code") or "")).upper())


def _find_prev_obs_entry(
    prev_map: dict[str, dict[str, Any]],
    *,
    c_id: str,
    i_name: str,
    norm_name: str,
    occurrence: int,
    idx: int,
) -> tuple[dict[str, Any] | None, str | None]:
    canonical = f"obs_item:{c_id}:{norm_name}#{occurrence}"
    if canonical in prev_map:
        return prev_map[canonical], None

    for cand_name in dict.fromkeys((i_name.lower().strip(), norm_name)):
        leg_exact = f"obs_item:{c_id}:{cand_name}:{idx}"
        if leg_exact in prev_map:
            return prev_map[leg_exact], leg_exact

    prefixes = tuple(
        dict.fromkeys((f"obs_item:{c_id}:{i_name.lower().strip()}:", f"obs_item:{c_id}:{norm_name}:"))
    )
    legacy_matches: list[tuple[int, str]] = []
    for k in prev_map:
        for pref in prefixes:
            if k.startswith(pref):
                tail = k[len(pref) :]
                if tail.isdigit():
                    legacy_matches.append((int(tail), k))
                break
    if legacy_matches:
        legacy_matches.sort(key=lambda pair: pair[0])
        if occurrence < len(legacy_matches):
            chosen_key = legacy_matches[occurrence][1]
            return prev_map[chosen_key], chosen_key

    return None, None


def check_grades_and_notify(*, notify: bool = True) -> dict[str, Any]:
    """
    Polls Kepler (OBS), preserves prior course snapshots across transient per-course failures,
    diffs against monotonic grade history, and sends Push Notifications on new or updated grades.
    """
    if not get_stored_credentials():
        return {"ok": False, "error": "İTÜ hesap bilgileri henüz girilmedi."}

    prev_snapshot = store.get("grades_snapshot", default={}) or {}
    was_initialized = bool(prev_snapshot.get("initialized"))
    prev_map: dict[str, dict[str, Any]] = dict(prev_snapshot.get("flat_map") or {})
    prev_courses_by_id: dict[str, dict[str, Any]] = {
        _course_key(pc): pc for pc in (prev_snapshot.get("courses") or []) if _course_key(pc)
    }

    errors: list[str] = []
    obs_data: dict[str, Any] = {"semester_name": "", "courses": []}

    try:
        obs_data = kepler_client.fetch_current_semester_grades()
    except Exception as exc:
        log.warning("Kepler grade check error: %s", exc)
        errors.append(f"ÖBS: {exc}")

    if not obs_data.get("courses") and errors:
        status = {
            "ok": False,
            "last_checked": utc_now_iso(),
            "errors": errors,
        }
        store.set("grades_last_status", status)
        return status

    for w in obs_data.get("warnings") or []:
        errors.append(str(w))

    letter_failed = bool(obs_data.get("letter_fetch_failed"))
    courses: list[dict[str, Any]] = []
    for raw_c in obs_data.get("courses") or []:
        c = dict(raw_c)
        cid = _course_key(c)
        prev_c = prev_courses_by_id.get(cid)
        if c.get("obs_fetch_failed") and prev_c and prev_c.get("obs_items"):
            log.info("Preserving previous obs_items for %s after transient fetch error", c.get("code"))
            c["obs_items"] = prev_c["obs_items"]
        if letter_failed and not _is_meaningful_grade(c.get("letter_grade")) and prev_c and _is_meaningful_grade(prev_c.get("letter_grade")):
            c["letter_grade"] = prev_c["letter_grade"]
        c.pop("obs_fetch_failed", None)
        courses.append(c)

    # Build flat map of all entered grades for diffing
    current_map: dict[str, dict[str, Any]] = {}
    obs_lookup_meta: dict[str, tuple[str, str, str, int, int]] = {}

    for c in courses:
        c_id = _course_key(c)
        c_code = c.get("code") or c.get("title") or "Ders"

        if _is_meaningful_grade(c.get("letter_grade")):
            key = f"obs_letter:{c_id}"
            current_map[key] = {
                "course": c_code,
                "name": "Harf Notu",
                "grade": str(c["letter_grade"]).strip(),
                "source": "ÖBS",
                "kind": "letter",
                "extra": "",
            }

        name_counts: dict[str, int] = {}
        for idx, item in enumerate(c.get("obs_items") or []):
            i_name = str(item.get("name") or "Değerlendirme").strip()
            norm_name = _norm_key_text(i_name)
            occ = name_counts.get(norm_name, 0)
            name_counts[norm_name] = occ + 1

            if not item.get("has_grade"):
                continue

            key = f"obs_item:{c_id}:{norm_name}#{occ}"
            obs_lookup_meta[key] = (c_id, i_name, norm_name, occ, idx)
            extras: list[str] = []
            if item.get("average"):
                extras.append(f"Sınıf Ort: {item['average']}")
            if item.get("rank") and item.get("student_count"):
                extras.append(f"Sıra: {item['rank']}/{item['student_count']}")
            current_map[key] = {
                "course": c_code,
                "name": i_name,
                "grade": _format_num(item["grade"]),
                "source": "ÖBS",
                "kind": "exam",
                "extra": " • ".join(extras),
            }

        for item in c.get("ninova_items") or []:
            if not item.get("has_grade") or item.get("is_summary"):
                continue
            i_name = str(item["name"]).strip()
            key = f"ninova_item:{c_id}:{_norm_key_text(i_name)}"
            current_map[key] = {
                "course": c_code,
                "name": i_name,
                "grade": _format_num(item["grade"]),
                "source": "Ninova",
                "kind": "ninova",
                "extra": item.get("description") or "",
            }

    changes: list[dict[str, Any]] = []
    retired_legacy_keys: set[str] = set()

    for key, entry in current_map.items():
        if key in obs_lookup_meta:
            c_id, i_name, norm_name, occ, idx = obs_lookup_meta[key]
            old_entry, legacy_key = _find_prev_obs_entry(
                prev_map,
                c_id=c_id,
                i_name=i_name,
                norm_name=norm_name,
                occurrence=occ,
                idx=idx,
            )
            if legacy_key:
                retired_legacy_keys.add(legacy_key)
        else:
            old_entry = prev_map.get(key)

        if not was_initialized:
            continue

        if old_entry is None:
            changes.append({"type": "new", **entry})
            if notify:
                if entry["kind"] == "letter":
                    title = f"🎓 Harf Notu Açıklandı: {entry['course']}"
                    body = f"{entry['course']} harf notun ÖBS'ye girildi: {entry['grade']}"
                else:
                    title = f"📊 Yeni Not ({entry['source']}): {entry['course']}"
                    body = f"{entry['name']}: {entry['grade']}"
                    if entry["extra"]:
                        body += f" ({entry['extra']})"
                send_notification(title, body, category="grade", url="/#grades", tag=key)
        elif not _grades_equal(old_entry.get("grade"), entry["grade"]):
            changes.append({"type": "updated", "old_grade": old_entry.get("grade"), **entry})
            if notify:
                title = f"🔄 Not Güncellendi ({entry['source']}): {entry['course']}"
                body = f"{entry['name']}: {old_entry.get('grade')} → {entry['grade']}"
                if entry["extra"]:
                    body += f" ({entry['extra']})"
                send_notification(title, body, category="grade", url="/#grades", tag=key)

    # Monotonic flat_map: never drop previously seen grade keys on transient partial Kepler responses
    persisted_map: dict[str, dict[str, Any]] = {
        k: v for k, v in prev_map.items() if k not in retired_legacy_keys
    }
    persisted_map.update(current_map)

    new_snapshot = {
        "initialized": True,
        "semester_id": obs_data.get("semester_id") or prev_snapshot.get("semester_id"),
        "semester_name": obs_data.get("semester_name") or prev_snapshot.get("semester_name") or "Aktif Dönem",
        "courses": courses,
        "flat_map": persisted_map,
        "total_graded_items": len(current_map),
        "last_checked": utc_now_iso(),
        "errors": errors,
    }
    store.set("grades_snapshot", new_snapshot)
    store.set(
        "grades_last_status",
        {
            "ok": True,
            "last_checked": new_snapshot["last_checked"],
            "changes_count": len(changes),
            "baseline_created": not was_initialized,
            "errors": errors,
        },
    )

    return {
        "ok": True,
        "baseline_created": not was_initialized,
        "changes": changes,
        "total_graded_items": len(current_map),
        "courses_count": len(courses),
        "last_checked": new_snapshot["last_checked"],
        "errors": errors,
    }


def get_semesters_catalog() -> list[dict[str, Any]]:
    saved = store.get("semesters_catalog")
    if isinstance(saved, list) and saved:
        gpa_map = store.get("semester_gpa_map", default={}) or {}
        if gpa_map:
            for s in saved:
                st = gpa_map.get(s.get("code", ""))
                if st:
                    s["yano"] = st.get("yano", s.get("yano", ""))
                    s["gano"] = st.get("gano", s.get("gano", ""))
                    s["credit"] = st.get("credit", s.get("credit", ""))
                    s["class_year"] = st.get("class_year", s.get("class_year", ""))
        return saved
    return []


def get_semester_detail(sem_id: int, *, force_refresh: bool = False) -> dict[str, Any]:
    """
    Fetches & caches courses, letter grades, and in-term assessments for a past semester.
    """
    cache_key = f"past_semester:{sem_id}"
    cached = store.get(cache_key)
    if not force_refresh and isinstance(cached, dict) and cached.get("courses") is not None:
        return cached

    if not get_stored_credentials():
        raise ITULoginError("İTÜ hesabı bağlı değil.")

    # Ensure catalog exists
    catalog = get_semesters_catalog()
    if not catalog:
        sem_data = kepler_client._api_get("/api/ogrenci/DonemListesi/")
        raw_sems = sorted(
            sem_data.get("ogrenciDonemListesi") or [],
            key=lambda d: int(d.get("akademikDonemId") or 0),
            reverse=True,
        )
        gpa_map = store.get("semester_gpa_map", default={}) or {}
        catalog = []
        for idx, s in enumerate(raw_sems):
            sid = int(s.get("akademikDonemId") or 0)
            scode = str(s.get("donemKodu") or "").strip()
            raw_label = str(s.get("akademikDonemAdi") or scode).replace(" - ", " ").replace(" Dönemi", "").strip()
            st = gpa_map.get(scode, {})
            catalog.append(
                {
                    "id": sid,
                    "code": scode,
                    "name": raw_label,
                    "is_current": idx == 0,
                    "yano": st.get("yano", ""),
                    "gano": st.get("gano", ""),
                    "credit": st.get("credit", ""),
                    "class_year": st.get("class_year", ""),
                }
            )
        store.set("semesters_catalog", catalog)

    sem_meta = next((s for s in catalog if int(s["id"]) == int(sem_id)), {"id": sem_id, "name": str(sem_id)})

    reg_courses = (
        kepler_client._api_get(f"/api/ogrenci/sinif/KayitliSinifListesi/{sem_id}").get("kayitSinifResultList") or []
    )
    letter_rows = (
        kepler_client._api_get(f"/api/ogrenci/Sinif/SinifHarfNotuListesi/{sem_id}").get("sinifHarfNotuResultList") or []
    )

    letter_by_crn: dict[str, dict[str, Any]] = {}
    for row in letter_rows:
        crn = str(row.get("crn") or "").strip()
        if crn:
            letter_by_crn[crn] = row

    courses_out: list[dict[str, Any]] = []
    seen_crns: set[str] = set()

    for c in reg_courses:
        sinif_id = c.get("sinifId")
        crn = str(c.get("crn") or "").strip()
        seen_crns.add(crn)
        brans = str(c.get("bransKodu") or "").strip()
        dkod = str(c.get("dersKodu") or c.get("dersNo") or "").strip()
        if brans and dkod and not dkod.upper().startswith(brans.upper()):
            code = f"{brans} {dkod}"
        else:
            code = dkod or brans
        title = str(c.get("dersAdiTR") or c.get("dersAdiEN") or code).strip()
        l_row = letter_by_crn.get(crn, {})
        harf = str(l_row.get("harfNotu") or "").strip()

        obs_items: list[dict[str, Any]] = []
        if sinif_id:
            try:
                in_term = kepler_client._api_get(f"/api/ogrenci/Sinif/SinifDonemIciNotListesi/{sinif_id}")
                for item in in_term.get("sinifDonemIciNotListesi") or []:
                    score = item.get("not")
                    if not _is_meaningful_grade(score):
                        continue
                    obs_items.append(
                        {
                            "name": str(item.get("degerlendirmeOlcutuAdi") or "Değerlendirme").strip(),
                            "grade": _format_num(score),
                            "has_grade": True,
                            "weight": _format_num(item.get("degerlendirmeKatkisi")),
                            "average": _format_num(item.get("ortalama")),
                            "rank": item.get("sinifSirasi"),
                            "student_count": item.get("ogrenciSayisi"),
                        }
                    )
            except Exception:
                pass

        courses_out.append(
            {
                "sinif_id": sinif_id,
                "crn": crn,
                "code": code,
                "title": title,
                "letter_grade": harf if _is_meaningful_grade(harf) else "",
                "obs_items": obs_items,
            }
        )

    # Include any courses appearing only in SinifHarfNotuListesi
    for crn, row in letter_by_crn.items():
        if crn in seen_crns:
            continue
        brans = str(row.get("bransKodu") or "").strip()
        dkod = str(row.get("dersKodu") or row.get("dersNo") or "").strip()
        if brans and dkod and not dkod.upper().startswith(brans.upper()):
            code = f"{brans} {dkod}"
        else:
            code = dkod or brans
        harf = str(row.get("harfNotu") or "").strip()
        courses_out.append(
            {
                "sinif_id": None,
                "crn": crn,
                "code": code,
                "title": str(row.get("dersAdiTR") or row.get("dersAdiEN") or code).strip(),
                "letter_grade": harf if _is_meaningful_grade(harf) else "",
                "obs_items": [],
            }
        )

    result = {
        "semester": sem_meta,
        "courses": courses_out,
        "fetched_at": utc_now_iso(),
    }
    store.set(cache_key, result)
    return result


def get_cached_grades() -> dict[str, Any]:
    snap = store.get("grades_snapshot")
    if isinstance(snap, dict) and snap.get("initialized"):
        return snap
    return {
        "initialized": False,
        "semester_name": "",
        "courses": [],
        "total_graded_items": 0,
        "last_checked": None,
        "errors": [],
    }
