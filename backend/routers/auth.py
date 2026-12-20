"""Admin login."""
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.orm import Session

from backend.auth import authenticate, create_access_token, current_admin
from backend.database import get_db
from backend.models import AdminUser

router = APIRouter(prefix="/auth", tags=["Authentication"])


@router.post("/login")
def login(form: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)):
    """Check username and password; return a JWT access token."""
    admin = authenticate(db, form.username, form.password)
    if admin is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Incorrect username or password")
    admin.last_login = datetime.now()
    db.commit()
    token, expires_in = create_access_token(admin.username)
    return {"access_token": token, "token_type": "bearer", "expires_in": expires_in, "username": admin.username}


@router.get("/me")
def me(admin: AdminUser = Depends(current_admin)):
    return {"username": admin.username,
            "last_login": admin.last_login.isoformat(timespec="seconds") if admin.last_login else None}
