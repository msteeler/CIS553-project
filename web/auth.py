"""Password hashing and opaque database sessions for the same-origin UI."""

import hashlib
import hmac
import os
import re
import secrets
import time
from collections import defaultdict, deque
from threading import Lock
from uuid import uuid4

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select

from .store import sessions, users


COOKIE = "rfq_session"
SESSION_SECONDS = 8 * 60 * 60
ATTEMPTS = defaultdict(deque)
ATTEMPTS_LOCK = Lock()


def credentials(data):
    # Validate credentials and normalize the username for consistent lookup.
    username, password = data.get("username"), data.get("password")
    if not isinstance(username, str) or not re.fullmatch(r"[a-zA-Z0-9_.@-]{3,80}", username):
        raise ValueError("Username must contain 3–80 letters, numbers or . _ @ -.")
    if not isinstance(password, str) or not 12 <= len(password) <= 128:
        raise ValueError("Use a password between 12 and 128 characters.")
    return username.casefold(), password


def password_hash(password, salt=None):
    # Generate a salted PBKDF2 password hash; never store the plaintext password.
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 600000).hex()
    return salt + ":" + digest


def valid_password(password, saved):
    # Recompute the hash with the stored salt and compare in constant time.
    salt = saved.split(":")[0]
    calculated_hash = password_hash(password, salt)
    return hmac.compare_digest(calculated_hash, saved)


def throttle(request):
    # Limit authentication attempts per client within a rolling one-minute window.
    key = request.client.host if request.client else "local"
    now = time.monotonic()
    with ATTEMPTS_LOCK:
        attempts = ATTEMPTS[key]
        while attempts and attempts[0] < now - 60:
            attempts.popleft()
        if len(attempts) >= 10:
            raise HTTPException(429, "Too many authentication attempts. Try again in a minute.")
        attempts.append(now)
        # Expire inactive clients as well as individual attempt timestamps.
        for old_key in list(ATTEMPTS):
            if not ATTEMPTS[old_key] or ATTEMPTS[old_key][-1] < now - 60:
                del ATTEMPTS[old_key]


def new_session(engine, user_id):
    # Generate session and CSRF tokens, storing only a hash of the session token.
    token, csrf = secrets.token_urlsafe(32), secrets.token_hex(32)
    with engine.begin() as connection:
        connection.execute(sessions.delete().where(sessions.c.expires <= int(time.time())))
        connection.execute(sessions.insert().values(token_hash=hashlib.sha256(token.encode()).hexdigest(),
            user_id=user_id, csrf=csrf, expires=int(time.time()) + SESSION_SECONDS))
    return token, csrf


def current_user(request):
    # Look up an active, unexpired session and check CSRF for state-changing requests.
    token = request.cookies.get(COOKIE, "")
    with request.app.state.db.connect() as connection:
        row = connection.execute(select(users.c.id, users.c.username, users.c.role, users.c.display_name, sessions.c.csrf)
            .join(sessions, sessions.c.user_id == users.c.id)
            .where(users.c.is_active.is_(True), sessions.c.token_hash == hashlib.sha256(token.encode()).hexdigest(), sessions.c.expires > int(time.time()))).mappings().first()
    if row is None:
        raise HTTPException(401, "Please sign in.")
    if request.method not in {"GET", "HEAD", "OPTIONS"} and not hmac.compare_digest(request.headers.get("x-csrf-token", ""), row["csrf"]):
        raise HTTPException(403, "Session check failed. Reload the page and try again.")
    return {**row, 'display_name': row['display_name'] or row['username']}


def require_role(request, *roles):
    # Reject authenticated users whose role is not permitted for this operation.
    user = current_user(request)
    if user['role'] not in roles:
        raise HTTPException(403, 'This action is not available for your account role.')
    return user


def register_routes(app, db, json_body):
    # Register authentication endpoints using the shared application and database.
    dummy_hash = password_hash("unused password for authentication timing")

    @app.post("/api/auth/{action}")
    async def authenticate(action: str, request: Request):
        # Handle registration, login and logout; public registration cannot create administrators.
        if action not in {"register", "login", "logout"}:
            raise HTTPException(404, "Unknown authentication action.")
        if action == "logout":
            current_user(request)
            with db.begin() as connection:
                connection.execute(sessions.delete().where(sessions.c.token_hash == hashlib.sha256(request.cookies[COOKIE].encode()).hexdigest()))
            response = JSONResponse({"ok": True})
            response.delete_cookie(COOKIE)
            return response
        throttle(request)
        body = await json_body(request)
        username, password = credentials(body)
        if action == "register":
            role = body.get("role", "analyst")
            if role not in {"analyst", "vendor"}:
                raise ValueError("Choose analyst or vendor.")
            user = {"id": str(uuid4()), "username": username, "role": role, "password_hash": password_hash(password),
                    "display_name": username}
            with db.begin() as connection:
                connection.execute(users.insert().values(**user))
        else:
            with db.connect() as connection:
                user = connection.execute(select(users).where(users.c.username == username)).mappings().first()
            valid = valid_password(password, user["password_hash"] if user else dummy_hash)
            if user is None or not valid or not user['is_active']:
                raise HTTPException(401, "Invalid username or password.")
        token, csrf = new_session(db, user["id"])
        response = JSONResponse({"username": username, "display_name": user['display_name'] or username, "role": user["role"], "csrf": csrf})
        response.set_cookie(COOKIE, token, httponly=True, samesite="lax", max_age=SESSION_SECONDS,
                            secure=os.environ.get("RFQ_SECURE_COOKIES") == "1" or request.url.scheme == "https")
        return response

    @app.get("/api/me")
    def me(request: Request):
        # Return the current account information and CSRF token.
        user = current_user(request)
        account = {}
        for key in ["username", "display_name", "role", "csrf"]:
            account[key] = user[key]
        return account
