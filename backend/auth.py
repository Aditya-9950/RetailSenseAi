"""Admin authentication: bcrypt password hashes and JWT access tokens."""
from datetime import datetime, timedelta, timezone

import bcrypt
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from jose import JWTError, jwt
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.config import settings
from backend.database import get_db
from backend.models import AdminUser

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/login")
_DUMMY_HASH = bcrypt.hashpw(b"dummy-password", bcrypt.gensalt())


def _bytes(password: str) -> bytes:
    return password.encode()[:72]          # bcrypt only reads the first 72 bytes


def hash_password(password: str) -> str:
    return bcrypt.hashpw(_bytes(password), bcrypt.gensalt()).decode()


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(_bytes(password), password_hash.encode())
    except ValueError:
        return False


def create_admin(db: Session, username: str, password: str) -> AdminUser:
    if len(password) < 8:
        raise ValueError("password must be at least 8 characters")
    admin = db.scalar(select(AdminUser).where(AdminUser.username == username))
    if admin is None:
        admin = AdminUser(username=username, password_hash=hash_password(password))
        db.add(admin)
    else:
        admin.password_hash = hash_password(password)   # running it again resets the password
    db.commit()
    return admin


def authenticate(db: Session, username: str, password: str) -> AdminUser | None:
    admin = db.scalar(select(AdminUser).where(AdminUser.username == username))
    if admin is None:
        # Still run one bcrypt check so a wrong username takes as long as a wrong password.
        bcrypt.checkpw(_bytes(password), _DUMMY_HASH)
        return None
    return admin if verify_password(password, admin.password_hash) else None


def create_access_token(username: str) -> tuple[str, int]:
    """Returns (token, lifetime in seconds)."""
    lifetime = timedelta(minutes=settings.JWT_EXPIRE_MINUTES)
    payload = {"sub": username, "exp": datetime.now(timezone.utc) + lifetime}
    return jwt.encode(payload, settings.JWT_SECRET, algorithm=settings.JWT_ALGORITHM), int(lifetime.total_seconds())


def current_admin(token: str = Depends(oauth2_scheme), db: Session = Depends(get_db)) -> AdminUser:
    """FastAPI dependency: every protected route requires a valid, unexpired token."""
    error = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Not logged in or session expired",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = jwt.decode(token, settings.JWT_SECRET, algorithms=[settings.JWT_ALGORITHM])
    except JWTError:
        raise error
    admin = db.scalar(select(AdminUser).where(AdminUser.username == payload.get("sub", "")))
    if admin is None:
        raise error
    return admin
