import os
import secrets
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException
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


@router.post("/register")
def register(user: UserCreate, db: Session = Depends(get_db)):

    if db.query(User).filter(User.email == user.email).first():
        raise HTTPException(400, "Email already registered")

    if db.query(User).filter(User.username == user.username).first():
        raise HTTPException(400, "Username already taken")

    new_user = User(
        username=user.username,
        email=user.email,
        password=hash_password(user.password)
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

    db_user = db.query(User).filter(
        User.email == user.email
    ).first()

    if not db_user:
        raise HTTPException(
            status_code=401,
            detail="Invalid credentials"
        )

    if not verify_password(
        user.password,
        db_user.password
    ):
        raise HTTPException(
            status_code=401,
            detail="Invalid credentials"
        )

    access_token = create_access_token(
        data={
            "sub": db_user.email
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
    if not verify_password(
        data.current_password,
        current_user.password
    ):
        raise HTTPException(
            status_code=400,
            detail="Current password is incorrect"
        )

    if len(data.new_password) < 6:
        raise HTTPException(
            status_code=400,
            detail="Password must be at least 6 characters"
        )

    current_user.password = hash_password(
        data.new_password
    )

    db.commit()

    return {
        "message": "Password changed successfully"
    }


@router.post("/reset-password/request", status_code=200)
def request_password_reset(data: PasswordResetRequest, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.email == data.email).first()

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

    if reset.created_at:
        age = datetime.utcnow() - reset.created_at
        if age > timedelta(minutes=RESET_TOKEN_EXPIRE_MINUTES):
            raise HTTPException(
                status_code=400,
                detail="Reset token has expired"
            )

    if len(data.new_password) < 6:
        raise HTTPException(
            status_code=400,
            detail="Password must be at least 6 characters"
        )

    user = db.query(User).filter(
        User.id == reset.user_id
    ).first()

    if not user:
        raise HTTPException(
            status_code=400,
            detail="Invalid or expired reset token"
        )

    user.password = hash_password(
        data.new_password
    )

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

    # verificar username duplicado
    if data.username and data.username != current_user.username:
        existing_username = db.query(User).filter(
            User.username == data.username
        ).first()

        if existing_username:
            raise HTTPException(
                status_code=400,
                detail="Username already exists"
            )

        current_user.username = data.username

    # verificar email duplicado
    if data.email and data.email != current_user.email:
        existing_email = db.query(User).filter(
            User.email == data.email
        ).first()

        if existing_email:
            raise HTTPException(
                status_code=400,
                detail="Email already exists"
            )

        current_user.email = data.email

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(400, "Email or username already exists")

    db.refresh(current_user)

    return {
        "message": "Profile updated successfully",
        "user": {
            "id": current_user.id,
            "username": current_user.username,
            "email": current_user.email
        }
    }
