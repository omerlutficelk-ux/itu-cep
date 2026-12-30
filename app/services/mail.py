from __future__ import annotations

import email
import imaplib
import logging
import re
from datetime import datetime, timedelta, timezone
from email.header import decode_header
from email.message import Message
from email.utils import parseaddr, parsedate_to_datetime
from typing import Any

from bs4 import BeautifulSoup

from app.services.itu_auth import get_stored_credentials
from app.services.push import send_notification
from app.storage import store, utc_now_iso

log = logging.getLogger(__name__)

IMAP_HOST = "imap.itu.edu.tr"
IMAP_PORT = 993
IMAP_TIMEOUT = 15
FETCH_LIMIT = 45

TR_TZ = timezone(timedelta(hours=3))

BULK_SUBJECT_TAGS = (
    "[tumokul]",
    "[tümokul]",
    "[vefat]",
    "[ogrenciler]",
    "[öğrenciler]",
    "[personel]",
    "[mezun]",
)

BULK_SENDERS = (
    "protokol@itu.edu.tr",
    "kurumsaliletisim@itu.edu.tr",
    "ginova@itu.edu.tr",
    "sustainability@itu.edu.tr",
    "aybe-duyurular@itu.edu.tr",
    "sks@itu.edu.tr",
    "kariyer@itu.edu.tr",
)

NINOVA_COURSE_RE = re.compile(
    r"^([^,]{2,60}),\s*([A-ZÇĞİÖŞÜ]{2,5}\s*\d{3}[A-Z]?)\s+dersin(?:e|deki)\s+['\"]([^'\"]+)['\"]",
    re.I,
)
GENERIC_COURSE_CODE_RE = re.compile(r"\b([A-Z]{3})[\s\-]?(\d{3}[A-Z]?)\b")


def _decode_mime_text(raw: str | None) -> str:
    if not raw:
        return ""
    parts: list[str] = []
    for chunk, enc in decode_header(raw):
        if isinstance(chunk, bytes):
            charset = (enc or "utf-8").strip().lower()
            if charset in ("unknown-8bit", "default"):
                charset = "utf-8"
            try:
                parts.append(chunk.decode(charset, errors="replace"))
            except LookupError:
                parts.append(chunk.decode("utf-8", errors="replace"))
        else:
            parts.append(str(chunk))
    return " ".join("".join(parts).split())


def _parse_date_iso(raw_date: str | None) -> str:
    if not raw_date:
        return utc_now_iso()
    try:
        dt = parsedate_to_datetime(raw_date)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=TR_TZ)
        return dt.astimezone(timezone.utc).isoformat()
    except Exception:
        return utc_now_iso()


def _classify_message(from_name: str, from_addr: str, subject: str) -> dict[str, Any]:
    fn_low = from_name.replace("İ", "i").replace("I", "ı").lower()
    fa_low = from_addr.lower().strip()
    sub_low = subject.replace("İ", "i").replace("I", "ı").lower()

    # 1. Ninova Announcement / Homework / Class File notification
    if "ninova" in fn_low or "ninova" in sub_low:
        m = NINOVA_COURSE_RE.search(subject)
        if m:
            prof = m.group(1).strip()
            course = " ".join(m.group(2).upper().split())
            topic = m.group(3).strip()
            return {
                "source": "Ninova",
                "course": course,
                "sender": prof,
                "display_title": topic,
                "subtitle": subject,
                "is_course": True,
            }
        mc = GENERIC_COURSE_CODE_RE.search(subject)
        course = f"{mc.group(1)} {mc.group(2)}" if mc else ""
        return {
            "source": "Ninova",
            "course": course,
            "sender": "Ninova",
            "display_title": subject,
            "subtitle": "",
            "is_course": True,
        }

    # 2. İTÜ Moodle Notification
    if "moodle" in sub_low or "moodle" in fn_low:
        mc = GENERIC_COURSE_CODE_RE.search(subject)
        course = f"{mc.group(1)} {mc.group(2)}" if mc else ""
        clean_sub = re.sub(r"^.*?moodle bildirimi\s*\|\s*", "", subject, flags=re.I).strip()
        clean_sub = re.sub(r"^\d{6}-\d+-[A-Z]{3}-\d{3}[A-Z]?:\s*", "", clean_sub).strip()
        return {
            "source": "Moodle",
            "course": course,
            "sender": from_name or "İTÜ Moodle",
            "display_title": clean_sub or subject,
            "subtitle": "",
            "is_course": True,
        }

    # 3. Mass / Bulk Campus Announcements ([Tumokul], [Vefat], Portal blasts, external non-ITU)
    if (
        any(tag in sub_low for tag in BULK_SUBJECT_TAGS)
        or fa_low in BULK_SENDERS
        or "duyuru" in fa_low
        or "portal" in fn_low
        or not fa_low.endswith("itu.edu.tr")
    ):
        return {
            "source": "Duyuru" if fa_low.endswith("itu.edu.tr") else "Diğer",
            "course": "",
            "sender": from_name or fa_low or "İTÜ",
            "display_title": subject or "(Konusuz)",
            "subtitle": "",
            "is_course": False,
        }

    # 4. Direct İTÜ Mail (Professor, Assistant, Department, Student Affairs)
    if fa_low == "noreply@itu.edu.tr":
        is_course = any(k in sub_low for k in ("ders", "sınav", "sinav", "not", "öbs", "obs", "ödev", "odev"))
    else:
        is_course = True

    mc = GENERIC_COURSE_CODE_RE.search(subject)
    course = f"{mc.group(1)} {mc.group(2)}" if mc else ""

    return {
        "source": "İTÜ Mail",
        "course": course,
        "sender": from_name or fa_low,
        "display_title": subject or "(Konusuz)",
        "subtitle": fa_low if from_name else "",
        "is_course": is_course,
    }


def _parse_header_item(uid_str: str, flags_bytes: bytes, hdr_bytes: bytes) -> dict[str, Any]:
    msg = email.message_from_bytes(hdr_bytes)
    raw_from = _decode_mime_text(msg.get("From", ""))
    disp_name, addr = parseaddr(raw_from)
    disp_name = disp_name.strip(" \"'")
    subject = _decode_mime_text(msg.get("Subject", ""))
    date_iso = _parse_date_iso(msg.get("Date"))
    is_seen = b"\\Seen" in flags_bytes

    meta = _classify_message(disp_name, addr, subject)
    return {
        "uid": int(uid_str),
        "from_name": disp_name,
        "from_addr": addr,
        "subject": subject,
        "date_iso": date_iso,
        "seen": is_seen,
        **meta,
    }


def _extract_uid_and_flags(meta_line: bytes) -> tuple[str | None, bytes]:
    m_uid = re.search(rb"UID\s+(\d+)", meta_line)
    m_flags = re.search(rb"FLAGS\s+\(([^)]*)\)", meta_line)
    uid = m_uid.group(1).decode("ascii") if m_uid else None
    flags = m_flags.group(1) if m_flags else b""
    return uid, flags


def check_mail_and_notify(*, notify: bool = True) -> dict[str, Any]:
    """
    Connects read-only to imap.itu.edu.tr:993 (BODY.PEEK only — never alters Seen flags),
    syncs latest messages, and sends Push Notifications ONLY for new course/professor items
    (Ninova, Moodle, or direct professor mails).
    """
    creds = get_stored_credentials()
    if not creds:
        return {"ok": False, "error": "İTÜ hesap bilgileri henüz girilmedi."}

    prev_cache = store.get("mail_inbox_cache", default={}) or {}
    was_initialized = bool(prev_cache.get("initialized"))
    last_seen_uid = int(prev_cache.get("last_seen_uid") or 0)
    existing_items: list[dict[str, Any]] = list(prev_cache.get("items") or [])
    notified_keys_list: list[str] = list(prev_cache.get("notified_keys") or [])
    notified_keys_set: set[str] = set(notified_keys_list)

    try:
        with imaplib.IMAP4_SSL(IMAP_HOST, IMAP_PORT, timeout=IMAP_TIMEOUT) as conn:
            conn.login(creds["username"], creds["password"])
            conn.select("INBOX", readonly=True)

            if was_initialized and last_seen_uid > 0:
                status, data = conn.uid("search", None, f"UID {last_seen_uid + 1}:*")
                raw_uids = data[0].split() if (status == "OK" and data and data[0]) else []
                # IMAP UID X:* always returns at least the max UID if <= last_seen_uid
                target_uids = [u for u in raw_uids if int(u) > last_seen_uid][-FETCH_LIMIT:]
            else:
                status, data = conn.uid("search", None, "ALL")
                all_uids = data[0].split() if (status == "OK" and data and data[0]) else []
                target_uids = all_uids[-FETCH_LIMIT:]

            fetched_items: list[dict[str, Any]] = []
            if target_uids:
                uid_csv = b",".join(target_uids)
                st_f, f_data = conn.uid(
                    "fetch",
                    uid_csv,
                    "(UID FLAGS BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)])",
                )
                if st_f == "OK" and f_data:
                    for idx_r, row in enumerate(f_data):
                        if not isinstance(row, tuple) or len(row) < 2:
                            continue
                        meta_blob = row[0] if isinstance(row[0], (bytes, bytearray)) else b""
                        if len(row) >= 3 and isinstance(row[2], (bytes, bytearray)):
                            meta_blob = meta_blob + b" " + row[2]
                        if idx_r + 1 < len(f_data) and isinstance(f_data[idx_r + 1], (bytes, bytearray)):
                            meta_blob = meta_blob + b" " + f_data[idx_r + 1]
                        uid_str, flags = _extract_uid_and_flags(meta_blob)
                        if uid_str:
                            fetched_items.append(_parse_header_item(uid_str, flags, row[1]))
    except Exception as exc:
        log.warning("ITU Mail IMAP check error: %s", exc)
        err = {"ok": False, "error": f"İTÜ Mail bağlantı hatası: {exc}", "last_checked": utc_now_iso()}
        store.set("mail_last_status", err)
        return err

    # Merge & deduplicate by UID (newest UID first)
    by_uid: dict[int, dict[str, Any]] = {int(it["uid"]): it for it in existing_items}
    new_items: list[dict[str, Any]] = []
    for it in fetched_items:
        if it["uid"] > last_seen_uid:
            new_items.append(it)
        by_uid[it["uid"]] = it

    merged = sorted(by_uid.values(), key=lambda x: x["uid"], reverse=True)[:60]
    max_uid = max((x["uid"] for x in merged), default=last_seen_uid)

    def _mail_dedup_keys(item: dict[str, Any]) -> tuple[str, str]:
        u_key = f"uid:{item['uid']}"
        s_key = (
            f"sig:{item.get('source', '')}:{item.get('course', '')}:"
            f"{str(item.get('sender', '')).strip().lower()}:"
            f"{str(item.get('display_title', '')).strip().lower()}:"
            f"{str(item.get('date_iso', ''))[:10]}"
        )
        return u_key, s_key

    if not was_initialized:
        for it in merged:
            uk, sk = _mail_dedup_keys(it)
            for k in (uk, sk):
                if k not in notified_keys_set:
                    notified_keys_set.add(k)
                    notified_keys_list.append(k)

    # Notify ONLY for new course/professor announcements & emails (never on initial baseline!)
    notified_count = 0
    if was_initialized and notify and new_items:
        course_news = [it for it in sorted(new_items, key=lambda x: x["uid"]) if it.get("is_course")]
        for it in course_news[-4:]:
            uid_key, sig_key = _mail_dedup_keys(it)
            if uid_key in notified_keys_set or sig_key in notified_keys_set:
                continue
            src = it["source"]
            c_part = f" ({it['course']})" if it.get("course") else ""
            if src == "Ninova":
                title = f"📢 Ninova{c_part}"
            elif src == "Moodle":
                title = f"📢 Moodle{c_part}"
            else:
                title = f"📩 İTÜ Mail{c_part}"
            body = f"{it['sender']}: {it['display_title']}"
            send_notification(
                title,
                body,
                category="mail",
                url="/#mail",
                tag=f"mail-{it['uid']}",
            )
            for k in (uid_key, sig_key):
                notified_keys_set.add(k)
                notified_keys_list.append(k)
            notified_count += 1

    now_iso = utc_now_iso()
    snapshot = {
        "initialized": True,
        "last_seen_uid": max_uid,
        "last_checked": now_iso,
        "items": merged,
        "notified_keys": notified_keys_list[-300:],
    }
    store.set("mail_inbox_cache", snapshot)
    store.set(
        "mail_last_status",
        {
            "ok": True,
            "last_checked": now_iso,
            "new_count": len(new_items) if was_initialized else 0,
            "notified_count": notified_count,
        },
    )

    return {
        "ok": True,
        "baseline_created": not was_initialized,
        "new_count": len(new_items) if was_initialized else 0,
        "notified_count": notified_count,
        "total_cached": len(merged),
        "last_checked": now_iso,
    }


def get_cached_mail() -> dict[str, Any]:
    saved = store.get("mail_inbox_cache")
    if isinstance(saved, dict) and saved.get("initialized"):
        return saved
    return {
        "initialized": False,
        "last_seen_uid": 0,
        "last_checked": None,
        "items": [],
    }


def _decode_part_payload(part: Message) -> str:
    payload = part.get_payload(decode=True)
    if not payload:
        return ""
    charset = (part.get_content_charset() or "utf-8").strip().lower()
    for cs in (charset, "utf-8", "iso-8859-9", "windows-1254"):
        try:
            return payload.decode(cs)
        except (LookupError, UnicodeDecodeError):
            continue
    return payload.decode("utf-8", errors="replace")


def _html_to_clean_text(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for bad in soup(["style", "script", "head"]):
        bad.decompose()
    for br in soup.find_all(["br", "p", "div", "tr", "li"]):
        br.append("\n")
    lines = [" ".join(line.split()) for line in soup.get_text().splitlines()]
    cleaned: list[str] = []
    for line in lines:
        if not line:
            if cleaned and cleaned[-1] != "":
                cleaned.append("")
        else:
            cleaned.append(line)
    return "\n".join(cleaned).strip()


def get_mail_detail(uid: int) -> dict[str, Any]:
    """Fetches full body of a single email by UID via read-only BODY.PEEK[] and caches it."""
    cache_key = f"mail_body:{uid}"
    cached = store.get(cache_key)
    if isinstance(cached, dict) and cached.get("body") is not None:
        return cached

    creds = get_stored_credentials()
    if not creds:
        raise RuntimeError("İTÜ hesap bilgileri henüz girilmedi.")

    raw_bytes = b""
    with imaplib.IMAP4_SSL(IMAP_HOST, IMAP_PORT, timeout=IMAP_TIMEOUT) as conn:
        conn.login(creds["username"], creds["password"])
        conn.select("INBOX", readonly=True)
        st, f_data = conn.uid("fetch", str(int(uid)).encode("ascii"), "(BODY.PEEK[])")
        if st == "OK" and f_data:
            for row in f_data:
                if isinstance(row, tuple) and len(row) >= 2:
                    raw_bytes = row[1]
                    break

    if not raw_bytes:
        raise ValueError("Mesaj içeriği bulunamadı.")

    msg = email.message_from_bytes(raw_bytes)
    plain_parts: list[str] = []
    html_parts: list[str] = []
    attachments: list[str] = []

    if msg.is_multipart():
        for part in msg.walk():
            disp = (part.get("Content-Disposition") or "").lower()
            fname = _decode_mime_text(part.get_filename())
            if "attachment" in disp or fname:
                if fname:
                    attachments.append(fname)
                continue
            ctype = part.get_content_type()
            if ctype == "text/plain":
                plain_parts.append(_decode_part_payload(part))
            elif ctype == "text/html":
                html_parts.append(_decode_part_payload(part))
    else:
        ctype = msg.get_content_type()
        if ctype == "text/html":
            html_parts.append(_decode_part_payload(msg))
        else:
            plain_parts.append(_decode_part_payload(msg))

    body_text = "\n\n".join(p.strip() for p in plain_parts if p.strip())
    if not body_text and html_parts:
        body_text = _html_to_clean_text("\n".join(html_parts))

    result = {
        "uid": int(uid),
        "subject": _decode_mime_text(msg.get("Subject", "")),
        "from": _decode_mime_text(msg.get("From", "")),
        "date_iso": _parse_date_iso(msg.get("Date")),
        "body": body_text[:30000] or "(İçerik boş)",
        "attachments": attachments,
    }
    store.set(cache_key, result)
    return result
