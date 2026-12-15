import os
import secrets
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.schemas.user import (
    UserCreate, UserLogin, PasswordChange,
    PasswordResetRequest, PasswordResetConfirm, UserUpdate,
)
from app.models.user import User
from app.db.dependencies import get_db
from app.auth.dependencies import get_current_user
from app.auth.hash import hash_password, verify_password
from app.auth.jwt_handler import create_access_token
from app.models.team_member import PasswordResetToken
from app.utils.email_service import send_password_reset_email


router = APIRouter(tags=["auth"])

RESET_TOKEN_EXPIRE_MINUTES = int(os.getenv("RESET_TOKEN_EXPIRE_MINUTES", "60"))
# Solo para desarrollo local: permite ver el token en la respuesta si no hay email.
RESET_TOKEN_IN_RESPONSE = os.getenv("RESET_TOKEN_IN_RESPONSE", "false").lower() == "true"


def _normalize_email(email: str) -> str:
    return email.strip().lower()


def _find_user_by_email(db: Session, email: str):
    return db.query(User).filter(func.lower(User.email) == _normalize_email(email)).first()


@router.post("/register")
def register(user: UserCreate, db: Session = Depends(get_db)):
    email = _normalize_email(user.email)
    username = user.username.strip()

    if _find_user_by_email(db, email):
        raise HTTPException(400, "Email already registered")

    if db.query(User).filter(func.lower(User.username) == username.lower()).first():
        raise HTTPException(400, "Username already taken")

    new_user = User(
        username=username,
        email=email,
        password=hash_password(user.password),
    )

    db.add(new_user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(400, "Email or username already registered")

    db.refresh(new_user)

    return {
        "message": "User created successfully"
    }


@router.post("/login")
def login(user: UserLogin, db: Session = Depends(get_db)):
    db_user = _find_user_by_email(db, user.email)

    if not db_user or not verify_password(user.password, db_user.password):
        raise HTTPException(
            status_code=401,
            detail="Invalid credentials"
        )

    access_token = create_access_token(
        data={
            "sub": db_user.email,
            "uid": db_user.id,
        }
    )

    return {
        "access_token": access_token,
        "token_type": "bearer",
        "user": {
            "id": db_user.id,
            "username": db_user.username,
            "email": db_user.email
        }
    }


@router.post("/change-password", status_code=200)
def change_password(
    data: PasswordChange,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if not verify_password(data.current_password, current_user.password):
        raise HTTPException(
            status_code=400,
            detail="Current password is incorrect"
        )

    current_user.password = hash_password(data.new_password)

    # Los enlaces de recuperación pendientes dejan de ser válidos.
    db.query(PasswordResetToken).filter(
        PasswordResetToken.user_id == current_user.id,
        PasswordResetToken.used == 0,
    ).update({"used": 1})

    db.commit()

    return {
        "message": "Password changed successfully"
    }


@router.post("/reset-password/request", status_code=200)
def request_password_reset(data: PasswordResetRequest, db: Session = Depends(get_db)):
    user = _find_user_by_email(db, data.email)

    # No revelamos si el email existe o no.
    response = {"message": "If that email exists, a reset link was sent"}

    if not user:
        return response

    db.query(PasswordResetToken).filter(
        PasswordResetToken.user_id == user.id,
        PasswordResetToken.used == 0
    ).update({"used": 1})
    db.commit()

    token = secrets.token_urlsafe(32)
    reset = PasswordResetToken(user_id=user.id, token=token)
    db.add(reset)
    db.commit()

    email_sent = send_password_reset_email(
        to_email=user.email,
        reset_token=token,
        username=user.username,
    )

    # Bandera explícita para desarrollo: si no hay proveedor de email configurado,
    # el token se puede devolver en la respuesta.
    if not email_sent and RESET_TOKEN_IN_RESPONSE:
        response["reset_token"] = token

    return response


@router.post("/reset-password/confirm", status_code=200)
def confirm_password_reset(
    data: PasswordResetConfirm,
    db: Session = Depends(get_db)
):
    reset = db.query(PasswordResetToken).filter(
        PasswordResetToken.token == data.token,
        PasswordResetToken.used == 0
    ).first()

    if not reset:
        raise HTTPException(
            status_code=400,
            detail="Invalid or expired reset token"
        )

    # Un token sin fecha de creación no se considera válido.
    if not reset.created_at:
        reset.used = 1
        db.commit()
        raise HTTPException(
            status_code=400,
            detail="Invalid or expired reset token"
        )

    age = datetime.utcnow() - reset.created_at
    if age > timedelta(minutes=RESET_TOKEN_EXPIRE_MINUTES):
        reset.used = 1
        db.commit()
        raise HTTPException(
            status_code=400,
            detail="Invalid or expired reset token"
        )

    user = db.query(User).filter(
        User.id == reset.user_id
    ).first()

    if not user:
        raise HTTPException(
            status_code=400,
            detail="Invalid or expired reset token"
        )

    user.password = hash_password(data.new_password)
    reset.used = 1

    db.commit()

    return {
        "message": "Password reset successfully. You can now log in."
    }


@router.put("/users/me", status_code=200)
def update_profile(
    data: UserUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    username = data.username.strip() if data.username else None
    email = _normalize_email(data.email) if data.email else None

    # verificar username duplicado
    if username and username.lower() != current_user.username.lower():
        existing_username = db.query(User).filter(
            func.lower(User.username) == username.lower()
        ).first()

        if existing_username:
            raise HTTPException(
                status_code=400,
                detail="Username already exists"
            )

        current_user.username = username

    # verificar email duplicado
    if email and email != _normalize_email(current_user.email or ""):
        existing_email = _find_user_by_email(db, email)

        if existing_email:
            raise HTTPException(
                status_code=400,
                detail="Email already exists"
            )

        current_user.email = email

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(400, "Email or username already exists")

    db.refresh(current_user)

    # Se emite un token nuevo: si el email cambió, el token anterior (que
    # llevaba el email como `sub`) dejaría de ser válido.
    access_token = create_access_token(
        data={"sub": current_user.email, "uid": current_user.id}
    )

    return {
        "message": "Profile updated successfully",
        "access_token": access_token,
        "token_type": "bearer",
        "user": {
            "id": current_user.id,
            "username": current_user.username,
            "email": current_user.email
        }
    }
