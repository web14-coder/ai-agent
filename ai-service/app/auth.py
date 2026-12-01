import hashlib
import hmac
import json
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Annotated, Any

import bcrypt
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.database import database, utc_now

bearer_scheme = HTTPBearer(auto_error=False)


def _token_digest(token_secret: str) -> str:
    return hashlib.sha256(token_secret.encode("utf-8")).hexdigest()


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("ascii"))
    except (ValueError, UnicodeEncodeError):
        return False


def create_access_token(
    connection: sqlite3.Connection,
    user_id: int,
    name: str,
    *,
    expires_in: timedelta | None = None,
) -> str:
    token_secret = secrets.token_urlsafe(40)
    now = datetime.now(timezone.utc).replace(microsecond=0)
    expires_at = (now + expires_in).strftime("%Y-%m-%d %H:%M:%S") if expires_in else None
    cursor = connection.execute(
        """
        INSERT INTO personal_access_tokens
            (tokenable_type, tokenable_id, name, token, abilities, expires_at, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "App\\Models\\User",
            user_id,
            name,
            _token_digest(token_secret),
            json.dumps(["*"]),
            expires_at,
            utc_now(),
            utc_now(),
        ),
    )
    connection.commit()
    return f"{cursor.lastrowid}|{token_secret}"


def user_from_bearer_token(token: str) -> dict[str, Any] | None:
    token_id, separator, token_secret = token.partition("|")
    if not separator or not token_id.isdecimal() or not token_secret:
        return None

    with database() as connection:
        access_token = connection.execute(
            """
            SELECT id, tokenable_id, token
            FROM personal_access_tokens
            WHERE id = ? AND tokenable_type = ?
              AND (expires_at IS NULL OR expires_at > ?)
            """,
            (int(token_id), "App\\Models\\User", utc_now()),
        ).fetchone()
        if access_token is None or not hmac.compare_digest(
            access_token["token"], _token_digest(token_secret)
        ):
            return None

        user = connection.execute(
            "SELECT id, name, email FROM users WHERE id = ?",
            (access_token["tokenable_id"],),
        ).fetchone()
        if user is None:
            return None
        connection.execute(
            "UPDATE personal_access_tokens SET last_used_at = ?, updated_at = ? WHERE id = ?",
            (utc_now(), utc_now(), access_token["id"]),
        )
        connection.commit()
        return dict(user)


def current_user(
    request: Request,
    credentials: Annotated[
        HTTPAuthorizationCredentials | None,
        Depends(bearer_scheme),
    ],
) -> dict[str, Any]:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(status_code=401, detail="Unauthenticated.")

    user = user_from_bearer_token(credentials.credentials)
    if user is None:
        raise HTTPException(status_code=401, detail="Unauthenticated.")
    request.state.current_user = user
    return user


CurrentUser = Annotated[dict[str, Any], Depends(current_user)]


def revoke_current_token(token: str) -> bool:
    token_id, separator, token_secret = token.partition("|")
    if not separator or not token_id.isdecimal() or not token_secret:
        return False

    with database() as connection:
        access_token = connection.execute(
            "SELECT id, token FROM personal_access_tokens WHERE id = ?",
            (int(token_id),),
        ).fetchone()
        if access_token is None or not hmac.compare_digest(
            access_token["token"], _token_digest(token_secret)
        ):
            return False
        connection.execute("DELETE FROM personal_access_tokens WHERE id = ?", (access_token["id"],))
        connection.commit()
    return True
