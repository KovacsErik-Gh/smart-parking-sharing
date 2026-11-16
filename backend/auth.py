"""Autentificare: parole hash-uite (PBKDF2-SHA256, salt per utilizator), JWT HS256 și rate limiter simplu."""
from __future__ import annotations

import hashlib
import hmac
import logging
import os
import secrets
import time
from collections import defaultdict, deque

import jwt

log = logging.getLogger("auth")
ITERATIONS = 310_000
ROLES = ("owner", "driver")
TOKEN_TTL_S = int(os.getenv("TOKEN_TTL_S", "3600"))


def hash_password(password: str, iterations: int = ITERATIONS) -> str:
    salt = os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations)
    return f"pbkdf2_sha256${iterations}${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _alg, iters, salt, digest = stored.split("$")
        dk = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(iters))
        return hmac.compare_digest(dk.hex(), digest)
    except (ValueError, TypeError):
        return False


_DUMMY_HASH = hash_password("dummy", iterations=1000)   # egalizează timpul când utilizatorul nu există


def jwt_secret() -> str:
    secret = os.getenv("JWT_SECRET")
    if not secret:
        secret = secrets.token_urlsafe(48)       # efemer: tokenurile se invalidează la repornire
        os.environ["JWT_SECRET"] = secret
        log.warning("JWT_SECRET nesetat: folosesc o cheie aleatoare efemeră")
    return secret


def create_token(username: str, role: str, now: float | None = None) -> str:
    now = now or time.time()
    return jwt.encode({"sub": username, "role": role, "iat": int(now), "exp": int(now + TOKEN_TTL_S)},
                      jwt_secret(), algorithm="HS256")


def decode_token(token: str) -> dict:
    """Ridică jwt.InvalidTokenError (inclusiv ExpiredSignatureError) pentru tokenuri invalide."""
    data = jwt.decode(token, jwt_secret(), algorithms=["HS256"], options={"require": ["exp", "sub", "role"]})
    if data["role"] not in ROLES:
        raise jwt.InvalidTokenError("rol necunoscut")
    return data


class RateLimiter:
    """Fereastră glisantă: cel mult `limit` apeluri / `window` secunde per cheie."""
    def __init__(self, limit: int, window: float):
        self.limit, self.window = limit, window
        self.hits: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, key: str, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        q = self.hits[key]
        while q and now - q[0] >= self.window:
            q.popleft()
        if len(q) >= self.limit:
            return False
        q.append(now)
        return True
