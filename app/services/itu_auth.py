from __future__ import annotations

import logging
import re
import threading
from dataclasses import dataclass
from typing import Any, Callable
from urllib.parse import parse_qs, urljoin, urlparse

import requests
from bs4 import BeautifulSoup

from app import config
from app.storage import store

log = logging.getLogger(__name__)

LOGIN_HOST = "girisv3.itu.edu.tr"
USERNAME_FIELD = "tbUserName"
PASSWORD_FIELD = "tbPassword"
LOGIN_BUTTON = "btnLogin"
LOGIN_STEPS = 12
LOGIN_TIMEOUT = 20

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


class ITULoginError(RuntimeError):
    """Raised when girisv3 SSO authentication fails."""


@dataclass
class SiteTarget:
    name: str
    base_url: str
    login_url: str
    done_check: Callable[[str], bool]


KEPLER_SITE = SiteTarget(
    name="kepler",
    base_url="https://obs.itu.edu.tr",
    login_url="https://obs.itu.edu.tr/ogrenci/Auth/Login",
    done_check=lambda url: url.startswith("https://obs.itu.edu.tr")
    and LOGIN_HOST not in url
    and "/login/" not in url.lower()
    and "/auth/login" not in url.lower(),
)

NINOVA_SITE = SiteTarget(
    name="ninova",
    base_url="https://ninova.itu.edu.tr",
    login_url="https://ninova.itu.edu.tr/Login.aspx?ReturnUrl=/Kampus1",
    done_check=lambda url: url.startswith("https://ninova.itu.edu.tr")
    and LOGIN_HOST not in url
    and "/login.aspx" not in url.lower(),
)

KAMPUSKART_SITE = SiteTarget(
    name="kampuskart",
    base_url="https://kampuskart.itu.edu.tr",
    login_url="https://kampuskart.itu.edu.tr/User/LoginITU",
    done_check=lambda url: url.startswith("https://kampuskart.itu.edu.tr")
    and LOGIN_HOST not in url
    and "/user/login" not in url.lower()
    and "/auth/login" not in url.lower(),
)


def get_stored_credentials() -> dict[str, str] | None:
    saved = store.get_encrypted("itu_credentials")
    if isinstance(saved, dict) and saved.get("username") and saved.get("password"):
        return {
            "username": str(saved["username"]).strip(),
            "password": str(saved["password"]),
            "student_no": str(saved.get("student_no") or "").strip(),
        }
    if config.ENV_ITU_USERNAME and config.ENV_ITU_PASSWORD:
        return {
            "username": config.ENV_ITU_USERNAME,
            "password": config.ENV_ITU_PASSWORD,
            "student_no": config.ENV_ITU_STUDENT_NO,
        }
    return None


def save_credentials(username: str, password: str, student_no: str = "") -> None:
    clean_user = username.strip()
    if "@itu.edu.tr" in clean_user.lower():
        clean_user = clean_user.split("@", 1)[0]
    store.set_encrypted(
        "itu_credentials",
        {
            "username": clean_user,
            "password": password,
            "student_no": student_no.strip(),
        },
    )
    store.delete("itu_session_cookies")


class ITUSessionManager:
    """
    Shared HTTP cookie jar + SSO authenticator across Kepler (OBS), Ninova, and KampüsKart.
    Persists cookies encrypted in storage so periodic checks reuse existing sessions.
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.http = requests.Session()
        self.http.headers["User-Agent"] = USER_AGENT
        self._active_username: str | None = None
        self._logged_in_sites: set[str] = set()

    def _ensure_credentials_loaded(self) -> dict[str, str]:
        creds = get_stored_credentials()
        if not creds:
            raise ITULoginError("İTÜ kullanıcı adı ve şifresi henüz ayarlanmamış.")
        if self._active_username != creds["username"]:
            self.http = requests.Session()
            self.http.headers["User-Agent"] = USER_AGENT
            self._active_username = creds["username"]
            self._logged_in_sites.clear()
            self._restore_cookies(creds["username"])
        return creds

    def _restore_cookies(self, username: str) -> None:
        saved = store.get_encrypted("itu_session_cookies")
        if not isinstance(saved, dict) or saved.get("username") != username:
            return
        for c in saved.get("cookies") or []:
            self.http.cookies.set(
                c["name"],
                c["value"],
                domain=c.get("domain"),
                path=c.get("path") or "/",
                expires=c.get("expires"),
                secure=bool(c.get("secure", True)),
            )
        self._logged_in_sites.update(saved.get("sites") or [])

    def _persist_cookies(self, username: str) -> None:
        cookies = [
            {
                "name": c.name,
                "value": c.value,
                "domain": c.domain,
                "path": c.path,
                "expires": c.expires,
                "secure": c.secure,
            }
            for c in self.http.cookies
        ]
        store.set_encrypted(
            "itu_session_cookies",
            {
                "username": username,
                "cookies": cookies,
                "sites": sorted(self._logged_in_sites),
            },
        )

    def reset(self) -> None:
        with self._lock:
            self.http = requests.Session()
            self.http.headers["User-Agent"] = USER_AGENT
            self._active_username = None
            self._logged_in_sites.clear()
            store.delete("itu_session_cookies")

    def clear_site_cookies(self, site: SiteTarget, *, include_sso: bool = False) -> None:
        with self._lock:
            host = (urlparse(site.base_url).hostname or "").lower()
            to_remove: list[tuple[str, str, str]] = []
            for c in self.http.cookies:
                cdom = (c.domain or "").lstrip(".").lower()
                if host and (cdom == host or cdom.endswith("." + host)):
                    to_remove.append((c.domain, c.path, c.name))
                elif include_sso and (
                    cdom == LOGIN_HOST
                    or cdom.endswith("." + LOGIN_HOST)
                    or cdom == "itu.edu.tr"
                ):
                    to_remove.append((c.domain, c.path, c.name))
            for dom, path, name in to_remove:
                try:
                    self.http.cookies.clear(domain=dom, path=path, name=name)
                except KeyError:
                    pass

    def mark_expired(self, site: SiteTarget, *, include_sso: bool = False) -> None:
        with self._lock:
            self._logged_in_sites.discard(site.name)
            self.clear_site_cookies(site, include_sso=include_sso)
            if include_sso:
                self._logged_in_sites.clear()
            if self._active_username:
                self._persist_cookies(self._active_username)

    def ensure_login(self, site: SiteTarget, *, force: bool = False) -> requests.Session:
        with self._lock:
            creds = self._ensure_credentials_loaded()
            if not force and site.name in self._logged_in_sites:
                return self.http
            if force:
                self._logged_in_sites.discard(site.name)
                self.clear_site_cookies(site)
            try:
                self._login_site(site, creds)
            except ITULoginError as exc:
                if "İTÜ Giriş başarısız:" in str(exc):
                    raise
                log.warning("Site login retry with full SSO cookie reset for %s (%s)", site.name, exc)
                self.clear_site_cookies(site, include_sso=True)
                self._logged_in_sites.clear()
                self._login_site(site, creds)
            self._logged_in_sites.add(site.name)
            self._persist_cookies(creds["username"])
            return self.http

    def request_site(
        self,
        site: SiteTarget,
        method: str,
        url_or_path: str,
        *,
        is_expired: Callable[[requests.Response], bool] | None = None,
        **kwargs: Any,
    ) -> requests.Response:
        """Send an HTTP request to an ITU site, automatically re-logging in if the session expired."""
        with self._lock:
            self.ensure_login(site)
            full_url = urljoin(site.base_url + "/", url_or_path.lstrip("/")) if not url_or_path.startswith("http") else url_or_path
            kwargs.setdefault("timeout", LOGIN_TIMEOUT)
            resp = self.http.request(method, full_url, **kwargs)

            low_url = resp.url.lower()
            expired = (
                LOGIN_HOST in low_url
                or "/login/selectidentity" in low_url
                or "/auth/login" in low_url
            )
            if not expired and is_expired is not None:
                expired = is_expired(resp)

            if expired:
                log.info("Session expired for %s, re-authenticating via girisv3...", site.name)
                self.mark_expired(site)
                self.ensure_login(site, force=True)
                resp = self.http.request(method, full_url, **kwargs)
            return resp

    def _login_site(self, site: SiteTarget, creds: dict[str, str]) -> None:
        log.info("Authenticating %s via girisv3...", site.name)
        try:
            resp = self.http.get(site.login_url, timeout=LOGIN_TIMEOUT)
            posted_password = False

            for _ in range(LOGIN_STEPS):
                if site.done_check(resp.url):
                    # Check there isn't a pending JS/meta redirect on the landing page
                    soup_check = BeautifulSoup(resp.text, "html.parser")
                    follow_check = _auto_redirect(resp, soup_check)
                    if follow_check is not None and (LOGIN_HOST in follow_check[1] or "/Auth/" in follow_check[1]):
                        method, r_url, r_data = follow_check
                        resp = self.http.request(method, r_url, data=r_data, timeout=LOGIN_TIMEOUT)
                        continue
                    log.info("Authenticated %s -> %s", site.name, resp.url)
                    return

                soup = BeautifulSoup(resp.text, "html.parser")

                if LOGIN_HOST in resp.url and soup.find("input", attrs={"name": _ends(PASSWORD_FIELD)}):
                    if posted_password:
                        err_msg = _extract_login_error(soup)
                        raise ITULoginError(f"İTÜ Giriş başarısız: {err_msg}")
                    resp = self._submit_girisv3(resp, soup, creds["username"], creds["password"])
                    posted_password = True
                elif "/login/SelectIdentity" in resp.url:
                    resp = self._select_identity(resp, soup, creds.get("student_no", ""))
                elif (follow := _auto_redirect(resp, soup)) is not None:
                    method, next_url, form_data = follow
                    resp = self.http.request(method, next_url, data=form_data, timeout=LOGIN_TIMEOUT)
                else:
                    # Sometimes KampüsKart lands on / or /Home/Index directly
                    if resp.url.startswith(site.base_url) and resp.ok and "CAPTCHA" not in resp.text:
                        return
                    raise ITULoginError(
                        f"{site.name} girişi beklenmeyen bir sayfada durdu: {resp.url.split('?')[0]}"
                    )

            raise ITULoginError(f"{site.name} giriş yönlendirmesi tamamlanamadı.")
        except requests.RequestException as exc:
            raise ITULoginError(f"{site.name} bağlantı hatası: {exc}") from exc

    def _submit_girisv3(
        self, resp: requests.Response, soup: BeautifulSoup, username: str, password: str
    ) -> requests.Response:
        pw_input = soup.find("input", attrs={"name": _ends(PASSWORD_FIELD)})
        form = pw_input.find_parent("form") if pw_input else None
        if form is None or not form.get("action"):
            form = soup.find("form", attrs={"action": True}) or form
        if form is None:
            raise ITULoginError("girisv3 giriş formu bulunamadı.")

        data = _form_fields(form)
        names = {k.rsplit("$", 1)[-1]: k for k in data} | {
            i["name"].rsplit("$", 1)[-1]: i["name"]
            for i in form.find_all("input", attrs={"name": True})
        }
        if not all(f in names for f in (USERNAME_FIELD, PASSWORD_FIELD, LOGIN_BUTTON)):
            raise ITULoginError("girisv3 form alanları değişmiş.")

        data[names[USERNAME_FIELD]] = username
        data[names[PASSWORD_FIELD]] = password
        btn = form.find("input", attrs={"name": names[LOGIN_BUTTON]})
        data[names[LOGIN_BUTTON]] = btn.get("value", "Giriş / Login") if btn else "Giriş / Login"

        target_url = urljoin(resp.url, form.get("action") or resp.url)
        return self.http.post(target_url, data=data, timeout=LOGIN_TIMEOUT)

    def _select_identity(
        self, resp: requests.Response, soup: BeautifulSoup, preferred_student_no: str
    ) -> requests.Response:
        candidates: list[tuple[str, bool, str]] = []
        seen: set[str] = set()
        for link in soup.select('a[href*="SetIdentity"]'):
            href = urljoin(resp.url, link["href"])
            if href in seen:
                continue
            seen.add(href)
            card = link.find_parent(class_=re.compile(r"\bcard\b")) or link.parent
            card_text = card.get_text(" ", strip=True).lower() if card else ""
            query = parse_qs(urlparse(href).query)
            ogr_no = (query.get("ogrNo") or [""])[0]
            is_active = "aktif" in card_text
            candidates.append((ogr_no, is_active, href))

        if not candidates:
            raise ITULoginError("ÖBS Kimlik Seçim ekranında seçilebilir öğrenci kaydı bulunamadı.")

        chosen_href = None
        if preferred_student_no:
            for ogr_no, _, href in candidates:
                if ogr_no == preferred_student_no:
                    chosen_href = href
                    break
        if not chosen_href:
            # Prefer active student record
            active = [href for _, is_act, href in candidates if is_act]
            chosen_href = active[0] if active else candidates[0][2]

        return self.http.get(chosen_href, timeout=LOGIN_TIMEOUT)


def _ends(suffix: str):
    return lambda name: bool(name) and name.rsplit("$", 1)[-1] == suffix


def _form_fields(form: Any) -> dict[str, str]:
    data: dict[str, str] = {}
    for inp in form.find_all("input", attrs={"name": True}):
        itype = (inp.get("type") or "text").lower()
        if itype in ("submit", "button", "image", "checkbox", "radio"):
            continue
        data[inp["name"]] = inp.get("value", "")
    return data


def _extract_login_error(soup: BeautifulSoup) -> str:
    for el in soup.select("[id*='lbl']:not(#lblEDevlet), [id*='Message'], [id*='Hata'], .alert, .error, .validation-summary-errors"):
        txt = " ".join(el.get_text(" ").split())
        if txt and "e-devlet" not in txt.lower():
            return txt
    return "Kullanıcı adı veya şifre hatalı olabilir."


def _auto_redirect(resp: requests.Response, soup: BeautifulSoup) -> tuple[str, str, dict[str, str] | None] | None:
    meta = soup.find("meta", attrs={"http-equiv": re.compile("refresh", re.I)})
    if meta and "url=" in (meta.get("content") or "").lower():
        raw_url = meta["content"].split("=", 1)[1].strip(" '\"")
        return "GET", urljoin(resp.url, raw_url), None

    for script in soup.find_all("script"):
        if script.get("src"):
            continue
        match = re.search(
            r"(?:window\.|document\.)?location(?:\.href)?\s*=\s*['\"]([^'\"]+)['\"]",
            script.get_text(),
        )
        if match:
            return "GET", urljoin(resp.url, match.group(1)), None

    for form in soup.find_all("form"):
        inputs = form.find_all("input")
        visible = [
            i for i in inputs if (i.get("type") or "text").lower() not in ("hidden", "submit")
        ]
        if inputs and not visible and form.get("action"):
            method = (form.get("method") or "GET").upper()
            return method, urljoin(resp.url, form["action"]), _form_fields(form)

    return None


itu_session = ITUSessionManager()
