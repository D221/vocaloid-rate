import logging
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

from app import crud, schemas
from app.config import get_secret_key, is_local_auth_mode
from app.database import SessionLocal
from app.security import ALGORITHM

logger = logging.getLogger(__name__)

# bcrypt and python-jose (which imports cryptography) are imported inside the
# functions that use them: an anonymous page view never verifies a password or
# decodes a token, so a crawler-driven cold start skips that import CPU.


oauth2_scheme = OAuth2PasswordBearer(tokenUrl="token", auto_error=False)
LOCAL_DEFAULT_EMAIL = "local@vocaloid-rate.local"


def get_or_create_local_user(db: Session) -> crud.models.User:
    user = crud.get_user_by_email(db, email=LOCAL_DEFAULT_EMAIL)
    if user:
        if not user.is_admin:
            user.is_admin = True
            db.commit()
            db.refresh(user)
        return user

    temp_password = secrets.token_urlsafe(24)
    user = crud.create_user(
        db, schemas.UserCreate(email=LOCAL_DEFAULT_EMAIL, password=temp_password)
    )
    user.is_admin = True
    db.commit()
    db.refresh(user)
    return user


def verify_password(plain_password: str, hashed_password: str) -> bool:
    import bcrypt

    # bcrypt expects bytes
    password_bytes = plain_password.encode("utf-8")
    hashed_bytes = hashed_password.encode("utf-8")
    return bcrypt.checkpw(password_bytes, hashed_bytes)


def get_password_hash(password: str) -> str:
    import bcrypt

    # bcrypt expects bytes, and returns a hashed byte string
    password_bytes = password.encode("utf-8")
    salt = bcrypt.gensalt()
    hashed_password = bcrypt.hashpw(password_bytes, salt)
    return hashed_password.decode("utf-8")


def authenticate_user(
    db: Session, identifier: str, password: str
) -> crud.models.User | None:
    user = crud.get_user_by_email(db, email=identifier)
    if not user:
        user = crud.get_user_by_username(db, username=identifier)

    if not user:
        logger.warning("Auth failed: User %s not found", identifier)
        return None

    if not verify_password(password, user.hashed_password):
        logger.warning("Auth failed: Incorrect password for user %s", identifier)
        return None

    return user


def create_access_token(data: dict, expires_delta: timedelta | None = None) -> str:
    from jose import jwt

    secret_key = get_secret_key()
    if secret_key is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Server configuration error: SECRET_KEY not set",
        )
    to_encode = data.copy()
    if expires_delta:
        expire = datetime.now(timezone.utc) + expires_delta
    else:
        expire = datetime.now(timezone.utc) + timedelta(minutes=15)
    to_encode.update({"exp": expire})
    encoded_jwt = jwt.encode(to_encode, secret_key, algorithm=ALGORITHM)
    return encoded_jwt


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _user_for_token(
    token: str, secret_key: str, db: Session
) -> crud.models.User | None:
    """Decode a JWT and return its user, or None for an invalid/unknown token."""
    from jose import JWTError, jwt

    try:
        payload = jwt.decode(token, secret_key, algorithms=[ALGORITHM])
    except JWTError:
        return None
    email: str | None = payload.get("sub")
    if email is None:
        return None
    return crud.get_user_by_email(db, email=email)


def _request_token(request: Request, token: str | None) -> str | None:
    """Bearer token wins; fall back to the cookie set by the login route."""
    return token if token is not None else request.cookies.get("access_token")


async def get_current_user(
    request: Request,
    token: str | None = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
) -> crud.models.User:
    if is_local_auth_mode():
        return get_or_create_local_user(db)

    token = _request_token(request, token)
    if token is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
            headers={"WWW-Authenticate": "Bearer"},
        )

    secret_key = get_secret_key()
    if secret_key is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Server configuration error: SECRET_KEY not set",
        )

    user = _user_for_token(token, secret_key, db)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Could not validate credentials",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


async def get_optional_current_user(
    request: Request,
    token: str | None = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
) -> crud.models.User | None:
    if is_local_auth_mode():
        return get_or_create_local_user(db)

    token = _request_token(request, token)
    secret_key = get_secret_key()
    if token is None or secret_key is None:
        return None
    return _user_for_token(token, secret_key, db)
