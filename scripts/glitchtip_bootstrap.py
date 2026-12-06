#!/usr/bin/env python3
"""Bootstrap a GlitchTip org/team/project + write the resulting DSN to disk.

Runs once at stack startup against a freshly-migrated GlitchTip instance.
Idempotent — re-runs against an already-bootstrapped instance just fetch
the existing DSN.

GlitchTip uses django-allauth (headless, browser-client only) for auth and
Sentry-compatible REST routes under ``/api/0/`` for orgs / teams / projects /
DSN keys. We sign up the configured admin email on a fresh instance (the
first user is auto-promoted to superuser); on a re-run we fall through to
login.

Inputs (env):
  GLITCHTIP_URL                      base URL, e.g. http://glitchtip-web:8989
  GLITCHTIP_BOOTSTRAP_EMAIL          superuser email
  GLITCHTIP_BOOTSTRAP_PASSWORD       superuser password
  GLITCHTIP_BOOTSTRAP_ORG            org slug (also used as display name)
  GLITCHTIP_BOOTSTRAP_TEAM           team slug
  GLITCHTIP_BOOTSTRAP_PROJECT        project slug (also used as display name)
  GLITCHTIP_DSN_FILE                 output path (volume-mounted)

Optional:
  GLITCHTIP_BOOTSTRAP_TIMEOUT_SECONDS  default 180
  GLITCHTIP_BOOTSTRAP_POLL_SECONDS     default 2

Stdlib only — runs on a stock python:3.12-alpine image.
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from http.cookiejar import CookieJar
from typing import Any


def _required_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        sys.exit(f"glitchtip-bootstrap: missing required env {name}")
    return value


URL = _required_env("GLITCHTIP_URL").rstrip("/")
EMAIL = _required_env("GLITCHTIP_BOOTSTRAP_EMAIL")
PASSWORD = _required_env("GLITCHTIP_BOOTSTRAP_PASSWORD")
ORG_SLUG = _required_env("GLITCHTIP_BOOTSTRAP_ORG")
TEAM_SLUG = _required_env("GLITCHTIP_BOOTSTRAP_TEAM")
PROJECT_SLUG = _required_env("GLITCHTIP_BOOTSTRAP_PROJECT")
DSN_FILE = _required_env("GLITCHTIP_DSN_FILE")

TIMEOUT_S = int(os.environ.get("GLITCHTIP_BOOTSTRAP_TIMEOUT_SECONDS", "180"))
POLL_S = int(os.environ.get("GLITCHTIP_BOOTSTRAP_POLL_SECONDS", "2"))

_jar = CookieJar()
_opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(_jar))


def _csrf_token() -> str | None:
    for cookie in _jar:
        if cookie.name == "csrftoken":
            return cookie.value
    return None


def request(method: str, path: str, body: dict | None = None) -> tuple[int, Any]:
    url = f"{URL}{path}"
    data = None
    headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if csrf := _csrf_token():
        headers["X-CSRFToken"] = csrf
        # Django's CSRF middleware enforces a same-origin Referer on
        # unsafe methods; without this we get a generic 403.
        headers["Referer"] = URL
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with _opener.open(req, timeout=30) as resp:
            payload = resp.read().decode("utf-8") or ""
            return resp.status, json.loads(payload) if payload.strip() else None
    except urllib.error.HTTPError as exc:
        text = (exc.read() or b"").decode("utf-8", errors="replace")
        try:
            parsed = json.loads(text) if text.strip() else None
        except json.JSONDecodeError:
            parsed = text
        return exc.code, parsed


def log(msg: str) -> None:
    print(f"[glitchtip-bootstrap] {msg}", flush=True)


def wait_for_glitchtip() -> None:
    deadline = time.monotonic() + TIMEOUT_S
    last_err = "no response"
    while time.monotonic() < deadline:
        try:
            req = urllib.request.Request(f"{URL}/api/0/", method="GET")
            with urllib.request.urlopen(req, timeout=5) as resp:
                if resp.status < 500:
                    log(f"glitchtip is up (status {resp.status})")
                    return
                last_err = f"HTTP {resp.status}"
        except urllib.error.HTTPError as exc:
            # 401/403/404 all mean "Django is responding" — good enough.
            if exc.code < 500:
                log(f"glitchtip is up (status {exc.code})")
                return
            last_err = f"HTTP {exc.code}"
        except (urllib.error.URLError, OSError) as exc:
            last_err = str(exc)
        time.sleep(POLL_S)
    sys.exit(f"glitchtip-bootstrap: glitchtip-web never came up within {TIMEOUT_S}s ({last_err})")


def prime_csrf_and_session() -> None:
    # GET any allauth endpoint to populate csrftoken + sessionid cookies.
    # The session cookie is set whether or not we're authenticated; it just
    # gates CSRF + remembers our identity after sign-in.
    request("GET", "/_allauth/browser/v1/auth/session")


def _is_already_authenticated(payload: Any) -> bool:
    return (
        isinstance(payload, dict)
        and payload.get("meta", {}).get("is_authenticated") is True
    )


def signup_or_login() -> None:
    # Try signup first — on a fresh GlitchTip the first user is auto-promoted
    # to superuser, which is exactly the role our bootstrap needs.
    status, body = request(
        "POST",
        "/_allauth/browser/v1/auth/signup",
        {"email": EMAIL, "password": PASSWORD},
    )
    if status == 200 and _is_already_authenticated(body):
        log(f"signed up + auto-superuser: {EMAIL}")
        return
    if status == 400 and _looks_like_email_exists(body):
        log(f"signup says email exists; logging in instead")
    else:
        log(f"signup unexpected response (status {status}); attempting login anyway: {body!r}")

    status, body = request(
        "POST",
        "/_allauth/browser/v1/auth/login",
        {"email": EMAIL, "password": PASSWORD},
    )
    if status == 200 and _is_already_authenticated(body):
        log(f"logged in as {EMAIL}")
        return
    sys.exit(f"glitchtip-bootstrap: login failed: HTTP {status} {body!r}")


def _looks_like_email_exists(body: Any) -> bool:
    if not isinstance(body, dict):
        return False
    for err in body.get("errors") or []:
        msg = (err.get("message") or "").lower()
        code = (err.get("code") or "").lower()
        if "exist" in msg or "exist" in code or err.get("param") == "email":
            return True
    return False


def ensure_organization() -> None:
    status, body = request("GET", f"/api/0/organizations/{ORG_SLUG}/")
    if 200 <= status < 300:
        log(f"org {ORG_SLUG!r} already exists")
        return
    if status != 404:
        sys.exit(f"glitchtip-bootstrap: org check failed: HTTP {status} {body}")
    status, body = request(
        "POST", "/api/0/organizations/", {"name": ORG_SLUG, "slug": ORG_SLUG}
    )
    if not (200 <= status < 300):
        sys.exit(f"glitchtip-bootstrap: org create failed: HTTP {status} {body}")
    log(f"created org {ORG_SLUG!r}")


def ensure_team() -> None:
    status, body = request("GET", f"/api/0/teams/{ORG_SLUG}/{TEAM_SLUG}/")
    if 200 <= status < 300:
        log(f"team {TEAM_SLUG!r} already exists")
        return
    if status != 404:
        sys.exit(f"glitchtip-bootstrap: team check failed: HTTP {status} {body}")
    status, body = request(
        "POST", f"/api/0/organizations/{ORG_SLUG}/teams/", {"slug": TEAM_SLUG}
    )
    if not (200 <= status < 300):
        sys.exit(f"glitchtip-bootstrap: team create failed: HTTP {status} {body}")
    log(f"created team {TEAM_SLUG!r}")


def ensure_project() -> None:
    status, body = request("GET", f"/api/0/projects/{ORG_SLUG}/{PROJECT_SLUG}/")
    if 200 <= status < 300:
        log(f"project {PROJECT_SLUG!r} already exists")
        return
    if status != 404:
        sys.exit(f"glitchtip-bootstrap: project check failed: HTTP {status} {body}")
    status, body = request(
        "POST",
        f"/api/0/teams/{ORG_SLUG}/{TEAM_SLUG}/projects/",
        {"name": PROJECT_SLUG, "slug": PROJECT_SLUG, "platform": "python"},
    )
    if not (200 <= status < 300):
        sys.exit(f"glitchtip-bootstrap: project create failed: HTTP {status} {body}")
    log(f"created project {PROJECT_SLUG!r}")


def fetch_dsn() -> str:
    status, body = request("GET", f"/api/0/projects/{ORG_SLUG}/{PROJECT_SLUG}/keys/")
    if not (200 <= status < 300):
        sys.exit(f"glitchtip-bootstrap: keys fetch failed: HTTP {status} {body}")
    if not isinstance(body, list) or not body:
        sys.exit(f"glitchtip-bootstrap: keys response had no entries: {body!r}")
    key = body[0]
    dsn = key.get("dsn", {}).get("public") if isinstance(key.get("dsn"), dict) else None
    if not dsn:
        sys.exit(f"glitchtip-bootstrap: could not extract public DSN from key: {key!r}")
    return dsn


def rewrite_dsn_host(dsn: str) -> str:
    # GlitchTip embeds GLITCHTIP_DOMAIN in the DSN. That value is correct
    # for browser users (e.g. http://localhost:8989) but the workers run
    # inside the compose network and can't resolve `localhost`. Substitute
    # the in-network authority we used to reach the API.
    dsn_parts = urllib.parse.urlsplit(dsn)
    target_parts = urllib.parse.urlsplit(URL)
    if dsn_parts.netloc.split("@", 1)[-1] == target_parts.netloc:
        return dsn  # already correct
    public_key = dsn_parts.username or ""
    new_netloc = f"{public_key}@{target_parts.netloc}" if public_key else target_parts.netloc
    rewritten = urllib.parse.urlunsplit(
        (target_parts.scheme, new_netloc, dsn_parts.path, dsn_parts.query, dsn_parts.fragment)
    )
    log(f"rewrote DSN host: {dsn_parts.netloc} → {target_parts.netloc}")
    return rewritten


def write_dsn(dsn: str) -> None:
    path = DSN_FILE
    parent = os.path.dirname(path) or "."
    os.makedirs(parent, exist_ok=True)
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(dsn + "\n")
    os.replace(tmp, path)
    os.chmod(path, 0o644)
    log(f"wrote DSN to {path}")


def main() -> None:
    log(f"target {URL}; org={ORG_SLUG} team={TEAM_SLUG} project={PROJECT_SLUG}")
    wait_for_glitchtip()
    prime_csrf_and_session()
    signup_or_login()
    ensure_organization()
    ensure_team()
    ensure_project()
    dsn = rewrite_dsn_host(fetch_dsn())
    write_dsn(dsn)
    log("done")


if __name__ == "__main__":
    main()
