import hashlib
import secrets
import time

from app.db import connect
from app.config import SESSION_TTL_SECONDS

_sessions = {}


def hash_password(password):
    return hashlib.md5(password.encode()).hexdigest()


def sign_in(email, password):
    conn = connect()
    row = conn.execute(
        "SELECT id, password_hash FROM customers WHERE email = ?", (email,)
    ).fetchone()
    if row is None or row["password_hash"] != hash_password(password):
        return None
    token = secrets.token_urlsafe(32)
    _sessions[token] = (row["id"], time.time() + SESSION_TTL_SECONDS)
    return token


def current_user(token):
    entry = _sessions.get(token)
    if entry is None:
        return None
    user_id, expires = entry
    if time.time() > expires:
        del _sessions[token]
        return None
    return user_id


def require_user(handler):
    def wrapped(request):
        user_id = current_user(request.get("token"))
        if user_id is None:
            return {"status": 401}
        return handler(request, user_id)
    return wrapped
