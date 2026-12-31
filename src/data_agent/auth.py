"""Sign-in for the hosted demo (AUTH=on): Google and GitHub OAuth, cookie sessions.

    GET  /auth/{provider}/login     -> redirect to the provider
    GET  /auth/{provider}/callback  -> sign in, set the session cookie, back to /
    POST /auth/logout

`authenticate` runs before every API route: it sets the request's user (see
user()), refuses changes without the X-Requested-With header (CSRF) and, in
hosted mode, refuses signed-out requests except to PUBLIC routes.

Settings: PUBLIC_URL (e.g. https://demo.example.com), GOOGLE_CLIENT_ID,
GOOGLE_CLIENT_SECRET, GITHUB_CLIENT_ID, GITHUB_CLIENT_SECRET, OWNER_EMAILS.
"""

import base64
import hashlib
import os
import secrets
import time
from collections import defaultdict, deque
from contextvars import ContextVar
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse

from data_agent import config, users
from data_agent.users import User

SESSION_COOKIE = "session"
STATE_COOKIE = "oauth_state"
# Routes open without sign-in.
PUBLIC = ("/auth/", "/api/me", "/api/industries", "/api/schedules/tick")
# Routes that change something without the header: the provider's redirect and
# the cron's token-protected tick.
NO_CSRF_HEADER = ("/auth/", "/api/schedules/tick")

PROVIDERS = {
    "google": {
        "authorize": "https://accounts.google.com/o/oauth2/v2/auth",
        "token": "https://oauth2.googleapis.com/token",
        "scope": "openid email profile",
    },
    "github": {
        "authorize": "https://github.com/login/oauth/authorize",
        "token": "https://github.com/login/oauth/access_token",
        "scope": "read:user user:email",
    },
}

CURRENT: ContextVar[User | None] = ContextVar("current_user", default=None)


def user() -> User:
    """The request's user: LOCAL without sign-in. Routes behind authenticate()
    always have one in hosted mode."""
    current = CURRENT.get()
    if current is None:
        if config.hosted():
            raise HTTPException(401, "Sign in first.")
        return users.LOCAL
    return current


async def authenticate(request: Request) -> None:
    """Set the request's user; refuse a signed-out request or a change without
    the CSRF header. Async: the user it sets must reach the route's thread."""
    path = request.url.path
    if not config.hosted():
        CURRENT.set(users.LOCAL)
        return
    if request.method not in ("GET", "HEAD", "OPTIONS") and not path.startswith(NO_CSRF_HEADER):
        if request.headers.get("x-requested-with") != "fetch":
            raise HTTPException(403, "Missing the X-Requested-With header.")
    token = request.cookies.get(SESSION_COOKIE)
    current = users.from_session(token) if token else None
    CURRENT.set(current)
    if current is None and not path.startswith(PUBLIC):
        raise HTTPException(401, "Sign in first.")


# ---- Limits on sign-in attempts per IP (one instance: kept in memory) -----------

ATTEMPTS_PER_MINUTE = 20
ATTEMPTS: dict[str, deque] = defaultdict(deque)


def check_rate(request: Request) -> None:
    ip = request.client.host if request.client else "?"
    now = time.time()
    attempts = ATTEMPTS[ip]
    while attempts and attempts[0] < now - 60:
        attempts.popleft()
    if len(attempts) >= ATTEMPTS_PER_MINUTE:
        raise HTTPException(429, "Too many sign-in attempts. Try again in a minute.")
    attempts.append(now)


# ---- OAuth --------------------------------------------------------------------

router = APIRouter()


def provider_or_404(provider: str) -> dict:
    settings = PROVIDERS.get(provider)
    if settings is None or not os.environ.get(f"{provider.upper()}_CLIENT_ID"):
        raise HTTPException(404, "No such sign-in provider.")
    return settings


def redirect_uri(provider: str) -> str:
    return f"{config.get('PUBLIC_URL').rstrip('/')}/auth/{provider}/callback"


def secure_cookies() -> bool:
    return os.environ.get("PUBLIC_URL", "").startswith("https://")


@router.get("/auth/{provider}/login")
def login(provider: str, request: Request) -> RedirectResponse:
    """Send the browser to the provider, with a state and a PKCE challenge
    kept in a short-lived cookie."""
    settings = provider_or_404(provider)
    check_rate(request)
    state = secrets.token_urlsafe(24)
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
    query = {
        "client_id": config.get(f"{provider.upper()}_CLIENT_ID"),
        "redirect_uri": redirect_uri(provider),
        "response_type": "code",
        "scope": settings["scope"],
        "state": state,
        "code_challenge": challenge.rstrip(b"=").decode(),
        "code_challenge_method": "S256",
    }
    response = RedirectResponse(f"{settings['authorize']}?{urlencode(query)}", 302)
    response.set_cookie(
        STATE_COOKIE,
        f"{provider}.{state}.{verifier}",
        max_age=600,
        path="/auth",
        httponly=True,
        secure=secure_cookies(),
        samesite="lax",
    )
    return response


@router.get("/auth/{provider}/callback")
def callback(
    provider: str, request: Request, code: str = "", state: str = "", error: str = ""
) -> RedirectResponse:
    """Check the state, trade the code for a token, read the verified email,
    sign in and set the session cookie."""
    settings = provider_or_404(provider)
    check_rate(request)
    saved = (request.cookies.get(STATE_COOKIE) or "").split(".", 2)
    if error or not code or len(saved) != 3 or saved[0] != provider:
        return RedirectResponse("/?signin=failed", 302)
    if not secrets.compare_digest(saved[1], state):
        return RedirectResponse("/?signin=failed", 302)
    try:
        token = exchange(provider, settings, code, saved[2])
        provider_id, email, name = identity(provider, token)
    except (httpx.HTTPError, KeyError, ValueError):
        return RedirectResponse("/?signin=failed", 302)
    if users.find_account(provider, provider_id) is None and not signup_allowed():
        return RedirectResponse("/?signin=full", 302)
    account = users.sign_in(provider, provider_id, email, name)
    response = RedirectResponse("/", 302)
    response.delete_cookie(STATE_COOKIE, path="/auth")
    response.set_cookie(
        SESSION_COOKIE,
        users.new_session(account.id),
        max_age=users.SESSION_SECONDS,
        path="/",
        httponly=True,
        secure=secure_cookies(),
        samesite="lax",
    )
    return response


def signup_allowed() -> bool:
    """Whether a new account may be made today (usage.py's daily.signups)."""
    from data_agent import usage  # imported here: usage imports this module's user()

    return usage.signup_allowed()


def exchange(provider: str, settings: dict, code: str, verifier: str) -> str:
    """The access token for an authorization code."""
    reply = httpx.post(
        settings["token"],
        data={
            "client_id": config.get(f"{provider.upper()}_CLIENT_ID"),
            "client_secret": config.get(f"{provider.upper()}_CLIENT_SECRET"),
            "code": code,
            "redirect_uri": redirect_uri(provider),
            "grant_type": "authorization_code",
            "code_verifier": verifier,
        },
        headers={"Accept": "application/json"},
        timeout=10,
    )
    reply.raise_for_status()
    return reply.json()["access_token"]


def identity(provider: str, token: str) -> tuple[str, str, str]:
    """(provider id, verified email, display name). ValueError: no verified email."""
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    if provider == "google":
        reply = httpx.get(
            "https://openidconnect.googleapis.com/v1/userinfo", headers=headers, timeout=10
        )
        reply.raise_for_status()
        info = reply.json()
        if not info.get("email_verified"):
            raise ValueError("unverified email")
        return info["sub"], info["email"], info.get("name") or info["email"]
    reply = httpx.get("https://api.github.com/user", headers=headers, timeout=10)
    reply.raise_for_status()
    info = reply.json()
    emails = httpx.get("https://api.github.com/user/emails", headers=headers, timeout=10)
    emails.raise_for_status()
    primary = [e["email"] for e in emails.json() if e.get("primary") and e.get("verified")]
    if not primary:
        raise ValueError("no verified primary email")
    return str(info["id"]), primary[0], info.get("name") or info["login"]


@router.post("/auth/logout")
def logout(request: Request) -> JSONResponse:
    # Under /auth/ (no CSRF header needed): only same-site requests carry the
    # SameSite=Lax cookie.
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        users.end_session(token)
    response = JSONResponse({"ok": True})
    response.delete_cookie(SESSION_COOKIE, path="/")
    return response
