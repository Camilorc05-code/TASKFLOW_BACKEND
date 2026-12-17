from fastapi import Depends, HTTPException
from fastapi.security import OAuth2PasswordBearer
from jose import jwt, JWTError
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import SECRET_KEY, ALGORITHM
from app.db.dependencies import get_db
from app.models.user import User

oauth2_scheme = OAuth2PasswordBearer(
    tokenUrl="login"
)


def get_current_user(
    token: str = Depends(oauth2_scheme),
    db: Session = Depends(get_db)
):
    credentials_exception = HTTPException(
        status_code=401,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )

    try:
        payload = jwt.decode(
            token,
            SECRET_KEY,
            algorithms=[ALGORITHM]
        )
        email = payload.get("sub")
        user_id = payload.get("uid")
        if not email and user_id is None:
            raise credentials_exception
    except JWTError:
        raise credentials_exception

    # Los tokens nuevos guardan el id del usuario, así el email se puede
    # cambiar sin invalidar la sesión. Los tokens viejos solo traen el email.
    if user_id is not None:
        user = db.query(User).filter(User.id == user_id).first()
    else:
        user = db.query(User).filter(
            func.lower(User.email) == str(email).strip().lower()
        ).first()

    if user is None:
        raise credentials_exception

    # Los JWT sin `ver` son legacy: solo siguen válidos mientras el usuario
    # no haya cambiado/restablecido su contraseña (token_version == 0).
    try:
        token_version = int(payload.get("ver", 0))
    except (TypeError, ValueError):
        raise credentials_exception

    if token_version != (user.token_version or 0):
        raise credentials_exception

    return user
