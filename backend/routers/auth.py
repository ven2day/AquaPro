"""Login/logout routes for the single-user application boundary."""

import os
import secrets

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from backend.auth import (
    CSRF_COOKIE,
    SESSION_COOKIE,
    auth_required,
    check_login_blocked,
    cookie_secure,
    login_client_key,
    make_session,
    public_mode,
    record_login_failure,
    record_login_success,
    revoke_session,
    secret_matches,
    valid_session_async,
)


router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginRequest(BaseModel):
    # Username/password is the explicit local/public configuration contract.
    # ``secret`` remains a compatible single-field presentation for the
    # existing login page; both forms validate against environment-only data.
    username: str | None = None
    password: str | None = None
    secret: str | None = None


@router.post("/login")
def login(data: LoginRequest, request: Request):
    """Establish an HTTP-only session after constant-time secret validation and rate-limit check."""
    client_key = login_client_key(
        request.client.host if request.client else None,
        request.headers.get("x-forwarded-for"),
    )
    retry_after = check_login_blocked(client_key)
    if retry_after > 0:
        return JSONResponse(
            {"detail": "Too many failed login attempts. Try again later."},
            status_code=429,
            headers={"Retry-After": str(retry_after)},
        )

    expected_username = (os.getenv("TRADINGAGENTS_AUTH_USERNAME") or "").strip()
    username_ok = (
        bool(expected_username and data.username and data.password)
        and secrets.compare_digest(data.username, expected_username)  # type: ignore[type-var]  # TODO: fix pre-existing mypy error
        and secret_matches(data.password)
    )
    secret_ok = secret_matches(data.secret)
    authenticated = (
        bool(expected_username) and username_ok
        if public_mode()
        else username_ok or secret_ok
    )
    if not authenticated:
        locked_for = record_login_failure(client_key)
        if locked_for > 0:
            return JSONResponse(
                {"detail": "Too many failed login attempts. Try again later."},
                status_code=429,
                headers={"Retry-After": str(locked_for)},
            )
        return JSONResponse({"detail": "Invalid credentials"}, status_code=401)

    record_login_success(client_key)
    session = make_session()
    csrf = secrets.token_urlsafe(24)
    response = JSONResponse({"status": "authenticated", "csrf_token": csrf})
    response.set_cookie(
        SESSION_COOKIE, session, httponly=True, secure=cookie_secure(), samesite="lax",
        max_age=12 * 60 * 60, path="/",
    )
    response.set_cookie(
        CSRF_COOKIE, csrf, httponly=False, secure=cookie_secure(), samesite="lax",
        max_age=12 * 60 * 60, path="/",
    )
    return response


@router.post("/logout")
def logout(request: Request):
    revoke_session(request.cookies.get(SESSION_COOKIE))
    response = JSONResponse({"status": "logged_out"})
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")
    return response


@router.get("/status")
async def status(request: Request):
    """Return session state and the non-secret CSRF token for split origins."""
    authenticated = not auth_required() or await valid_session_async(request.cookies.get(SESSION_COOKIE))
    return {
        "authenticated": authenticated,
        "csrf_token": request.cookies.get(CSRF_COOKIE) if authenticated else None,
    }


@router.get("/check")
def auth_check():
    """Return 204 when authenticated (AuthMiddleware rejects unauthenticated with 401)."""
    return Response(status_code=204)
