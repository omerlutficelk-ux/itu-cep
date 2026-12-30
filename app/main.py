from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app import config
from app.services.calendar import (
    add_custom_event,
    delete_custom_event,
    get_combined_calendar,
    sync_calendar_sources,
)
from app.services.grades import (
    check_grades_and_notify,
    get_cached_grades,
    get_semester_detail,
    get_semesters_catalog,
)
from app.services.halisaha import (
    check_halisaha_and_notify,
    get_cached_halisaha,
    get_watch_config,
    save_watch_config,
)
from app.services.itu_auth import (
    ITULoginError,
    KEPLER_SITE,
    NINOVA_SITE,
    get_stored_credentials,
    itu_session,
    save_credentials,
)
from app.services.mail import (
    check_mail_and_notify,
    get_cached_mail,
    get_mail_detail,
)
from app.services.profile import (
    fetch_and_cache_profile,
    get_cached_photo_bytes,
    get_cached_profile,
)
from app.services.push import (
    get_or_create_vapid_keys,
    list_subscriptions,
    remove_subscription,
    save_subscription,
    send_notification,
)
from app.services.yemekhane import get_daily_menu, get_food_details
from app.storage import store, utc_now_iso

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
log = logging.getLogger("itu_cep")

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
AUTH_COOKIE_NAME = "itu_cep_token"

_worker_lock = asyncio.Lock()
_last_halisaha_ts: float = 0.0
_last_grades_ts: float = 0.0
_last_mail_ts: float = 0.0
_last_profile_ts: float = 0.0
_last_calendar_ts: float = 0.0


def _expected_auth_token() -> str:
    if not config.APP_PIN:
        return ""
    return hmac.new(
        store.get_secret_bytes(),
        f"pin:{config.APP_PIN}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def require_auth(request: Request) -> None:
    if not config.APP_PIN:
        return
    cookie_tok = request.cookies.get(AUTH_COOKIE_NAME, "")
    header_tok = request.headers.get("X-App-Token", "")
    expected = _expected_auth_token()
    provided = cookie_tok or header_tok
    if not provided or not hmac.compare_digest(provided, expected):
        raise HTTPException(status_code=401, detail="PIN doğrulaması gerekli.")


async def run_periodic_checks(*, force_grades: bool = False, force_halisaha: bool = False) -> dict[str, Any]:
    global _last_halisaha_ts, _last_grades_ts, _last_mail_ts, _last_profile_ts, _last_calendar_ts

    if not get_stored_credentials():
        return {"skipped": True, "reason": "no_credentials"}

    async with _worker_lock:
        now = time.time()
        out: dict[str, Any] = {"ran_at": utc_now_iso()}

        if force_halisaha or (now - _last_halisaha_ts >= max(45, config.HALISAHA_INTERVAL_SECONDS - 15)):
            _last_halisaha_ts = now
            out["halisaha"] = await asyncio.to_thread(check_halisaha_and_notify, notify=True)

        if force_grades or (now - _last_grades_ts >= max(60, config.GRADES_INTERVAL_SECONDS - 15)):
            _last_grades_ts = now
            out["grades"] = await asyncio.to_thread(check_grades_and_notify, notify=True)

        if force_grades or (now - _last_mail_ts >= max(120, config.MAIL_INTERVAL_SECONDS - 15)):
            _last_mail_ts = now
            out["mail"] = await asyncio.to_thread(check_mail_and_notify, notify=True)

        if force_grades or (now - _last_profile_ts >= max(300, config.PROFILE_INTERVAL_SECONDS)):
            _last_profile_ts = now
            out["profile"] = await asyncio.to_thread(fetch_and_cache_profile, refresh_photo=False)

        if force_grades or (now - _last_calendar_ts >= max(900, config.CALENDAR_INTERVAL_SECONDS)):
            _last_calendar_ts = now
            out["calendar"] = await asyncio.to_thread(sync_calendar_sources)

        return out


async def _background_loop() -> None:
    await asyncio.sleep(5)
    while True:
        try:
            await run_periodic_checks()
        except Exception as exc:
            log.exception("Background check error: %s", exc)
        await asyncio.sleep(30)


@asynccontextmanager
async def lifespan(_: FastAPI):
    get_or_create_vapid_keys()
    # Warm today's cafeteria menu & student profile/balance asynchronously so /api/bootstrap is always instant
    asyncio.create_task(asyncio.to_thread(get_daily_menu, None, force_refresh=False))
    if get_stored_credentials() and not get_cached_profile().get("full_name"):
        asyncio.create_task(asyncio.to_thread(fetch_and_cache_profile, refresh_photo=True))
    bg_task = None
    if config.ENABLE_INTERNAL_SCHEDULER:
        bg_task = asyncio.create_task(_background_loop())
        log.info("Internal background scheduler started.")
    try:
        yield
    finally:
        if bg_task:
            bg_task.cancel()


app = FastAPI(title="İTÜ Cep", version="1.1.0", lifespan=lifespan)
app.add_middleware(GZipMiddleware, minimum_size=500)


# ---------------------------------------------------------------------- Models

class UnlockRequest(BaseModel):
    pin: str


class CredentialsRequest(BaseModel):
    username: str
    password: str
    student_no: str = ""


class HalisahaConfigRequest(BaseModel):
    enabled: bool = True
    days: list[int] = [0, 1, 2, 3, 4]
    start_hour: int = 18
    end_hour: int = 23
    custom_path: str = ""


class PushSubscribeRequest(BaseModel):
    subscription: dict[str, Any]
    device: str = "iPhone"


class PushUnsubscribeRequest(BaseModel):
    endpoint: str


class ExtraSettingsRequest(BaseModel):
    ntfy_topic: str = ""


class CustomEventRequest(BaseModel):
    title: str
    date: str
    time: str = ""
    kind: str = "midterm"
    course: str = ""
    location: str = ""


# --------------------------------------------------------------- Public & Cron

@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "time": utc_now_iso()}


@app.api_route("/api/cron/tick", methods=["GET", "POST"])
async def cron_tick(
    request: Request,
    secret: str = Query(default=""),
    force: bool = Query(default=False),
) -> dict[str, Any]:
    """
    External keep-alive & worker trigger endpoint (e.g. cron-job.org every 2 minutes).
    Keeps free cloud instances awake 24/7 and executes due checks.
    """
    if config.CRON_SECRET:
        hdr_secret = request.headers.get("X-Cron-Secret", "")
        provided = secret or hdr_secret
        if not provided or not hmac.compare_digest(provided, config.CRON_SECRET):
            raise HTTPException(status_code=403, detail="Geçersiz CRON_SECRET.")
    task = asyncio.create_task(run_periodic_checks(force_grades=force, force_halisaha=force))
    try:
        return await asyncio.wait_for(asyncio.shield(task), timeout=18.0)
    except asyncio.TimeoutError:
        return {"ok": True, "backgrounded": True, "ran_at": utc_now_iso()}


# ------------------------------------------------------------------------ Auth

@app.get("/api/auth/status")
def auth_status(request: Request) -> dict[str, Any]:
    if not config.APP_PIN:
        return {"pin_required": False, "unlocked": True}
    tok = request.cookies.get(AUTH_COOKIE_NAME, "") or request.headers.get("X-App-Token", "")
    unlocked = bool(tok) and hmac.compare_digest(tok, _expected_auth_token())
    return {"pin_required": True, "unlocked": unlocked}


@app.post("/api/auth/unlock")
def auth_unlock(payload: UnlockRequest, response: Response) -> dict[str, Any]:
    if not config.APP_PIN:
        return {"ok": True, "token": ""}
    if not hmac.compare_digest(payload.pin.strip(), config.APP_PIN):
        raise HTTPException(status_code=401, detail="Hatalı PIN kodu.")
    token = _expected_auth_token()
    response.set_cookie(
        key=AUTH_COOKIE_NAME,
        value=token,
        max_age=60 * 60 * 24 * 180,  # 180 days
        httponly=True,
        samesite="lax",
    )
    return {"ok": True, "token": token}


# ------------------------------------------------------------------- Bootstrap (All Tabs in 1ms)

@app.get("/api/bootstrap", dependencies=[Depends(require_auth)])
async def api_bootstrap(date: str | None = Query(default=None)) -> dict[str, Any]:
    """Single-roundtrip payload containing all 4 tabs + profile/balance from RAM cache for 0ms UI."""
    creds = get_stored_credentials()
    vapid = get_or_create_vapid_keys()
    subs = list_subscriptions()
    extra = store.get("extra_settings", default={}) or {}
    menu = await asyncio.to_thread(get_daily_menu, date, force_refresh=False)

    return {
        "profile": get_cached_profile(),
        "yemekhane": menu,
        "grades": {
            "snapshot": get_cached_grades(),
            "semesters": get_semesters_catalog(),
            "status": store.get("grades_last_status", default={}),
            "has_credentials": creds is not None,
        },
        "mail": {
            "inbox": get_cached_mail(),
            "status": store.get("mail_last_status", default={}),
            "has_credentials": creds is not None,
        },
        "calendar": {
            **get_combined_calendar(),
            "has_credentials": creds is not None,
        },
        "halisaha": {
            "config": get_watch_config(),
            "status": get_cached_halisaha(),
            "has_credentials": creds is not None,
        },
        "settings": {
            "has_credentials": creds is not None,
            "username": creds["username"] if creds else "",
            "student_no": creds.get("student_no", "") if creds else "",
            "vapid_public_key": vapid["public_key"],
            "subscribers_count": len(subs),
            "ntfy_topic": extra.get("ntfy_topic", ""),
            "notifications": store.list_notifications(limit=25),
        },
    }


# ----------------------------------------------------------- Profile & Balance

@app.get("/api/profile", dependencies=[Depends(require_auth)])
def api_get_profile() -> dict[str, Any]:
    return {"profile": get_cached_profile(), "has_credentials": get_stored_credentials() is not None}


@app.post("/api/profile/refresh", dependencies=[Depends(require_auth)])
async def api_refresh_profile() -> dict[str, Any]:
    res = await asyncio.to_thread(fetch_and_cache_profile, refresh_photo=False)
    return res


@app.get("/api/profile/photo")
async def api_profile_photo(request: Request, token: str = Query(default="")) -> Response:
    if config.APP_PIN:
        cookie_tok = request.cookies.get(AUTH_COOKIE_NAME, "")
        header_tok = request.headers.get("X-App-Token", "")
        provided = token or cookie_tok or header_tok
        if not provided or not hmac.compare_digest(provided, _expected_auth_token()):
            raise HTTPException(status_code=401, detail="PIN doğrulaması gerekli.")

    cached = get_cached_photo_bytes()
    if cached is None and get_stored_credentials():
        await asyncio.to_thread(fetch_and_cache_profile, refresh_photo=True)
        cached = get_cached_photo_bytes()

    if cached is None:
        raise HTTPException(status_code=404, detail="Profil fotoğrafı bulunamadı.")

    img_bytes, mime = cached
    return Response(
        content=img_bytes,
        media_type=mime,
        headers={"Cache-Control": "private, max-age=86400"},
    )


# ------------------------------------------------------------------- Yemekhane

@app.get("/api/yemekhane", dependencies=[Depends(require_auth)])
async def api_yemekhane(
    date: str | None = Query(default=None),
    refresh: bool = Query(default=False),
) -> dict[str, Any]:
    return await asyncio.to_thread(get_daily_menu, date, force_refresh=refresh)


@app.get("/api/yemekhane/detay/{food_id}", dependencies=[Depends(require_auth)])
async def api_yemek_detay(food_id: str) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(get_food_details, food_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ---------------------------------------------------------------------- Grades

@app.get("/api/grades", dependencies=[Depends(require_auth)])
def api_get_grades() -> dict[str, Any]:
    return {
        "snapshot": get_cached_grades(),
        "semesters": get_semesters_catalog(),
        "status": store.get("grades_last_status", default={}),
        "has_credentials": get_stored_credentials() is not None,
    }


@app.get("/api/grades/semester/{sem_id}", dependencies=[Depends(require_auth)])
async def api_get_past_semester(
    sem_id: int,
    refresh: bool = Query(default=False),
) -> dict[str, Any]:
    try:
        detail = await asyncio.to_thread(get_semester_detail, sem_id, force_refresh=refresh)
        return {"ok": True, "detail": detail}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/grades/check", dependencies=[Depends(require_auth)])
async def api_check_grades() -> dict[str, Any]:
    result = await asyncio.to_thread(check_grades_and_notify, notify=True)
    return {
        "result": result,
        "snapshot": get_cached_grades(),
        "semesters": get_semesters_catalog(),
    }


# ---------------------------------------------------------- Duyuru & İTÜ Mail

@app.get("/api/mail", dependencies=[Depends(require_auth)])
def api_get_mail() -> dict[str, Any]:
    return {
        "inbox": get_cached_mail(),
        "status": store.get("mail_last_status", default={}),
        "has_credentials": get_stored_credentials() is not None,
    }


@app.post("/api/mail/check", dependencies=[Depends(require_auth)])
async def api_check_mail() -> dict[str, Any]:
    res = await asyncio.to_thread(check_mail_and_notify, notify=True)
    return {"result": res, "inbox": get_cached_mail()}


@app.get("/api/mail/message/{uid}", dependencies=[Depends(require_auth)])
async def api_get_mail_detail(uid: int) -> dict[str, Any]:
    try:
        detail = await asyncio.to_thread(get_mail_detail, uid)
        return {"ok": True, "detail": detail}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ------------------------------------------------------ Takvim (Final + Ödev + Etkinlik)

@app.get("/api/calendar", dependencies=[Depends(require_auth)])
def api_get_calendar() -> dict[str, Any]:
    return {
        **get_combined_calendar(),
        "has_credentials": get_stored_credentials() is not None,
    }


@app.post("/api/calendar/sync", dependencies=[Depends(require_auth)])
async def api_sync_calendar() -> dict[str, Any]:
    res = await asyncio.to_thread(sync_calendar_sources)
    return {"result": res, "calendar": get_combined_calendar()}


@app.post("/api/calendar/events", dependencies=[Depends(require_auth)])
def api_add_calendar_event(payload: CustomEventRequest) -> dict[str, Any]:
    try:
        ev = add_custom_event(
            title=payload.title,
            date_str=payload.date,
            time_str=payload.time,
            kind=payload.kind,
            course=payload.course,
            location=payload.location,
        )
        return {"ok": True, "event": ev, "calendar": get_combined_calendar()}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/api/calendar/events/{event_id}", dependencies=[Depends(require_auth)])
def api_delete_calendar_event(event_id: str) -> dict[str, Any]:
    deleted = delete_custom_event(event_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Etkinlik bulunamadı.")
    return {"ok": True, "calendar": get_combined_calendar()}


# ------------------------------------------------------------------- Halı Saha

@app.get("/api/halisaha", dependencies=[Depends(require_auth)])
def api_get_halisaha() -> dict[str, Any]:
    return {
        "config": get_watch_config(),
        "status": get_cached_halisaha(),
        "has_credentials": get_stored_credentials() is not None,
    }


@app.post("/api/halisaha/config", dependencies=[Depends(require_auth)])
def api_save_halisaha_config(payload: HalisahaConfigRequest) -> dict[str, Any]:
    saved = save_watch_config(payload.model_dump())
    return {"ok": True, "config": saved}


@app.post("/api/halisaha/check", dependencies=[Depends(require_auth)])
async def api_check_halisaha() -> dict[str, Any]:
    status = await asyncio.to_thread(check_halisaha_and_notify, notify=True)
    return {"ok": status.get("ok", False), "status": status}


# ----------------------------------------------------------- Settings & WebPush

@app.get("/api/settings", dependencies=[Depends(require_auth)])
def api_get_settings() -> dict[str, Any]:
    creds = get_stored_credentials()
    vapid = get_or_create_vapid_keys()
    subs = list_subscriptions()
    extra = store.get("extra_settings", default={}) or {}
    return {
        "has_credentials": creds is not None,
        "username": creds["username"] if creds else "",
        "student_no": creds.get("student_no", "") if creds else "",
        "vapid_public_key": vapid["public_key"],
        "subscribers_count": len(subs),
        "ntfy_topic": extra.get("ntfy_topic", ""),
        "notifications": store.list_notifications(limit=25),
    }


@app.post("/api/settings/credentials", dependencies=[Depends(require_auth)])
async def api_save_credentials(payload: CredentialsRequest) -> dict[str, Any]:
    if not payload.username.strip() or not payload.password:
        raise HTTPException(status_code=400, detail="Kullanıcı adı ve şifre boş bırakılamaz.")

    save_credentials(payload.username, payload.password, payload.student_no)
    itu_session.reset()

    def _verify_and_prime() -> dict[str, Any]:
        # Test login against Ninova or Kepler via girisv3
        try:
            itu_session.ensure_login(KEPLER_SITE, force=True)
        except ITULoginError:
            itu_session.ensure_login(NINOVA_SITE, force=True)
        grade_res = check_grades_and_notify(notify=False)
        hali_res = check_halisaha_and_notify(notify=False)
        mail_res = check_mail_and_notify(notify=False)
        cal_res = sync_calendar_sources()
        prof_res = fetch_and_cache_profile(refresh_photo=True)
        return {"grades": grade_res, "halisaha": hali_res, "mail": mail_res, "calendar": cal_res, "profile": prof_res}

    try:
        sync_info = await asyncio.to_thread(_verify_and_prime)
    except ITULoginError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {
        "ok": True,
        "message": "İTÜ girişi doğrulandı ve ilk tarama tamamlandı!",
        "sync": sync_info,
    }


@app.post("/api/settings/extra", dependencies=[Depends(require_auth)])
def api_save_extra(payload: ExtraSettingsRequest) -> dict[str, Any]:
    clean_topic = payload.ntfy_topic.strip().strip("/")
    store.set("extra_settings", {"ntfy_topic": clean_topic})
    return {"ok": True, "ntfy_topic": clean_topic}


@app.post("/api/push/subscribe", dependencies=[Depends(require_auth)])
def api_push_subscribe(payload: PushSubscribeRequest) -> dict[str, Any]:
    try:
        total = save_subscription(payload.subscription, payload.device)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "subscribers_count": total}


@app.post("/api/push/unsubscribe", dependencies=[Depends(require_auth)])
def api_push_unsubscribe(payload: PushUnsubscribeRequest) -> dict[str, Any]:
    total = remove_subscription(payload.endpoint)
    return {"ok": True, "subscribers_count": total}


@app.post("/api/push/test", dependencies=[Depends(require_auth)])
async def api_push_test() -> dict[str, Any]:
    res = await asyncio.to_thread(
        send_notification,
        "🐝 İTÜ Cep Bildirim Testi",
        "Harika! Yeni bir ÖBS/Ninova notu girildiğinde veya Ayazağa Halı Saha boşaldığında bildirimler tam olarak böyle düşecek.",
        category="test",
        url="/",
    )
    return {"ok": True, "delivery": res}


# ------------------------------------------------------------ Static & PWA Root

@app.get("/sw.js")
def serve_sw() -> FileResponse:
    return FileResponse(
        STATIC_DIR / "sw.js",
        media_type="application/javascript",
        headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"},
    )


@app.get("/manifest.json")
def serve_manifest() -> FileResponse:
    return FileResponse(
        STATIC_DIR / "manifest.json",
        media_type="application/manifest+json",
        headers={"Cache-Control": "no-cache"},
    )


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
def serve_index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})
