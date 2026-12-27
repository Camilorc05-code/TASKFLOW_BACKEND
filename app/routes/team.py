import os
import secrets
from datetime import timedelta
from typing import List

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.dependencies import get_current_user
from app.auth.hash import hash_password
from app.auth.jwt_handler import create_access_token
from app.auth.permissions import assert_team_member, assert_team_owner, get_team
from app.auth.rate_limit import check_rate_limits, invite_checks
from app.auth.token_hash import (
    claim_single_use_token,
    hash_token,
    stored_token_matches,
    token_lookup_filter,
)
from app.db.dependencies import get_db
from app.models.backlog import BacklogItem, Sprint
from app.models.task import Task
from app.models.team_member import Team, TeamInvite, TeamMember, TeamProject
from app.models.user import User
from app.schemas.team import (
    InviteRegistrationRequest,
    TeamCreate,
    TeamInviteOut,
    TeamInviteRequest,
    TeamMemberOut,
    TeamOut,
    TeamProjectCreate,
    TeamProjectOut,
)
from app.utils.datetime_utils import utcnow
from app.utils.email_service import send_team_invite_email

router = APIRouter(prefix="/teams", tags=["teams"])


@router.post("/", response_model=TeamOut, status_code=201)
def create_team(
    data: TeamCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    team = Team(name=data.name, description=data.description, owner_id=current_user.id)
    db.add(team)
    db.flush()
    db.add(TeamMember(team_id=team.id, user_id=current_user.id, role="owner"))
    db.commit()
    db.refresh(team)
    return team


@router.get("/", response_model=List[TeamOut])
def list_teams(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    memberships = db.query(TeamMember).filter(TeamMember.user_id == current_user.id).all()
    team_ids = [m.team_id for m in memberships]
    return db.query(Team).filter(Team.id.in_(team_ids)).all()


@router.get("/{team_id}", response_model=TeamOut)
def get_team_detail(
    team_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return assert_team_member(db, team_id, current_user)


@router.delete("/{team_id}", status_code=204)
def delete_team(
    team_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    team = assert_team_owner(db, team_id, current_user)

    # Las tareas del equipo sobreviven al borrado, pero quedan sin equipo/proyecto.
    db.query(Task).filter(Task.team_id == team_id).update(
        {"team_id": None, "project_id": None, "assigned_to": None},
        synchronize_session=False,
    )
    db.query(BacklogItem).filter(BacklogItem.team_id == team_id).update(
        {"team_id": None, "sprint_id": None, "assignee_id": None},
        synchronize_session=False,
    )
    db.query(Sprint).filter(Sprint.team_id == team_id).update(
        {"team_id": None},
        synchronize_session=False,
    )
    db.query(TeamMember).filter(TeamMember.team_id == team_id).delete()
    db.query(TeamInvite).filter(TeamInvite.team_id == team_id).delete()
    db.query(TeamProject).filter(TeamProject.team_id == team_id).delete()
    db.delete(team)
    db.commit()


@router.get("/{team_id}/members", response_model=List[TeamMemberOut])
def list_members(
    team_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    assert_team_member(db, team_id, current_user)
    rows = (
        db.query(TeamMember, User)
        .join(User, User.id == TeamMember.user_id)
        .filter(TeamMember.team_id == team_id)
        .all()
    )
    return [
        TeamMemberOut(id=u.id, username=u.username, email=u.email, role=m.role)
        for m, u in rows
    ]


@router.delete("/{team_id}/members/{user_id}", status_code=204)
def remove_member(
    team_id: int,
    user_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    team = get_team(db, team_id)
    is_owner = team.owner_id == current_user.id
    is_self = current_user.id == user_id

    # Externos y miembros que intentan eliminar a otro: mismo 404 que si el
    # equipo no existiera. Así no se revela membresías ni existencia.
    if not is_owner and not is_self:
        raise HTTPException(404, "Team not found")
    if user_id == team.owner_id:
        raise HTTPException(400, "Cannot remove the team owner")

    m = db.query(TeamMember).filter(
        TeamMember.team_id == team_id,
        TeamMember.user_id == user_id,
    ).first()
    if not m:
        raise HTTPException(404, "Team not found")

    # Lo que tenía asignado en este equipo queda sin asignar.
    db.query(Task).filter(
        Task.team_id == team_id,
        Task.assigned_to == user_id,
    ).update({"assigned_to": None}, synchronize_session=False)
    db.query(BacklogItem).filter(
        BacklogItem.team_id == team_id,
        BacklogItem.assignee_id == user_id,
    ).update({"assignee_id": None}, synchronize_session=False)
    db.delete(m)
    db.commit()


@router.post("/{team_id}/invite", status_code=200)
def invite_member(
    team_id: int,
    data: TeamInviteRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    # Se limita antes de validar el equipo: también cuenta intentos de miembros
    # que prueban a escalar privilegios.
    check_rate_limits(db, request, invite_checks(request, current_user.id))

    team = assert_team_owner(db, team_id, current_user)

    email = data.email.strip().lower()

    existing_user = db.query(User).filter(func.lower(User.email) == email).first()
    if existing_user:
        already = db.query(TeamMember).filter(
            TeamMember.team_id == team_id,
            TeamMember.user_id == existing_user.id,
        ).first()
        if already:
            raise HTTPException(400, "This user is already a member of the team")

    db.query(TeamInvite).filter(
        TeamInvite.team_id == team_id,
        func.lower(TeamInvite.email) == email,
        TeamInvite.accepted == 0,
    ).update({"accepted": 2}, synchronize_session=False)

    token = secrets.token_urlsafe(32)
    # Nunca se persiste el token original: solo su hash.
    invite = TeamInvite(team_id=team_id, email=email, token_hash=hash_token(token))
    db.add(invite)
    db.commit()

    email_result = {}
    email_sent = bool(send_team_invite_email(
        to_email=email,
        team_name=team.name,
        invite_token=token,
        inviter_name=current_user.username,
        result=email_result,
    ))

    return {
        "message": (
            f"Invitation sent to {email}" if email_sent
            else f"Invitation created for {email}, but the email could not be sent"
        ),
        "email_sent": email_sent,
        "email_error": None if email_sent else email_result.get("error", "send_failed"),
        "invitation_created": True,
        "needs_register": existing_user is None,
        "team_name": team.name,
    }


@router.get("/{team_id}/invites", response_model=List[TeamInviteOut])
def list_invites(
    team_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    assert_team_owner(db, team_id, current_user)
    return db.query(TeamInvite).filter(
        TeamInvite.team_id == team_id,
        TeamInvite.accepted == 0,
    ).order_by(TeamInvite.created_at.desc()).all()


@router.delete("/{team_id}/invites/{invite_id}", status_code=204)
def cancel_invite(
    team_id: int,
    invite_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    assert_team_owner(db, team_id, current_user)
    invite = db.query(TeamInvite).filter(
        TeamInvite.id == invite_id,
        TeamInvite.team_id == team_id,
    ).first()
    if not invite:
        raise HTTPException(404, "Invite not found")
    db.delete(invite)
    db.commit()


INVITE_TOKEN_EXPIRE_HOURS = int(os.getenv("INVITE_TOKEN_EXPIRE_HOURS", "72"))


def _invite_is_expired(invite: TeamInvite) -> bool:
    if not invite.created_at:
        return True
    return (utcnow() - invite.created_at) > timedelta(hours=INVITE_TOKEN_EXPIRE_HOURS)


def _lookup_pending_invite(db: Session, token: str):
    """Valida token, estado y expiración exclusivamente en el backend."""
    invite = db.query(TeamInvite).filter(
        token_lookup_filter(TeamInvite, token)
    ).first()
    if not invite or not stored_token_matches(token, invite.token_hash, invite.token):
        return None, "Invalid invite token"
    if invite.accepted == 1:
        return None, "This invite has already been used"
    if invite.accepted == 2:
        return None, "This invite has been revoked"
    if _invite_is_expired(invite):
        return None, "This invite has expired"
    return invite, None


@router.get("/invites/preview", status_code=200)
def invite_preview(token: str, db: Session = Depends(get_db)):
    """Datos mínimos para mostrar el formulario correcto sin exponer el token."""
    invite, error = _lookup_pending_invite(db, token)
    if error:
        raise HTTPException(400, error)

    team = db.query(Team).filter(Team.id == invite.team_id).first()
    email = (invite.email or "").strip().lower()
    user = db.query(User).filter(func.lower(User.email) == email).first()
    return {
        "email": invite.email,
        "team_name": team.name if team else None,
        "status": "needs_login" if user else "needs_registration",
    }


@router.post("/invites/accept-registration", status_code=200)
def accept_invite_registration(
    data: InviteRegistrationRequest,
    db: Session = Depends(get_db),
):
    """Crea la cuenta del invitado y la incorpora al equipo en una transacción.

    El correo se toma únicamente de la invitación almacenada; el cliente no
    puede elegirlo ni alterarlo.
    """
    invite, error = _lookup_pending_invite(db, data.token)
    if error:
        raise HTTPException(400, error)

    email = (invite.email or "").strip().lower()
    username = data.username.strip()
    team = db.query(Team).filter(Team.id == invite.team_id).first()
    if not team:
        raise HTTPException(400, "The team for this invitation no longer exists")

    if db.query(User).filter(func.lower(User.email) == email).first():
        raise HTTPException(
            409,
            "An account already exists for this email. Sign in to accept the invitation.",
        )
    if db.query(User).filter(func.lower(User.username) == username.lower()).first():
        raise HTTPException(409, "Username already taken")

    try:
        # Bloqueo de fila + UPDATE condicional: evita aceptaciones simultáneas.
        # Cualquier fallo revierte también el reclamo del token.
        if claim_single_use_token(db, TeamInvite, data.token, "accepted") is None:
            raise HTTPException(400, "Invalid, expired, or already used invite token")

        user = User(
            username=username,
            email=email,
            password=hash_password(data.password),
        )
        db.add(user)
        db.flush()

        existing = db.query(TeamMember).filter(
            TeamMember.team_id == invite.team_id,
            TeamMember.user_id == user.id,
        ).first()
        if not existing:
            db.add(TeamMember(team_id=invite.team_id, user_id=user.id, role="member"))

        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except IntegrityError:
        db.rollback()
        if db.query(User).filter(func.lower(User.email) == email).first():
            raise HTTPException(
                409,
                "An account already exists for this email. Sign in to accept the invitation.",
            )
        if db.query(User).filter(func.lower(User.username) == username.lower()).first():
            raise HTTPException(409, "Username already taken")
        raise HTTPException(400, "Could not complete registration for this invitation")

    access_token = create_access_token(
        data={"sub": user.email, "uid": user.id},
        token_version=user.token_version or 0,
    )
    return {
        "message": f"You have joined {team.name}!",
        "access_token": access_token,
        "token_type": "bearer",
        "user": {"id": user.id, "username": user.username, "email": user.email},
        "team_id": team.id,
        "team_name": team.name,
    }


@router.post("/invites/accept", status_code=200)
def accept_invite(
    token: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    invite = db.query(TeamInvite).filter(
        token_lookup_filter(TeamInvite, token),
        TeamInvite.accepted == 0,
    ).first()

    invalid = HTTPException(400, "Invalid, expired, or already used invite token")

    if not invite or not stored_token_matches(token, invite.token_hash, invite.token):
        raise invalid

    if _invite_is_expired(invite):
        if claim_single_use_token(db, TeamInvite, token, "accepted") is not None:
            invite.accepted = 2
            db.commit()
        raise invalid

    # Un email equivocado no quema el enlace.
    if (current_user.email or "").strip().lower() != (invite.email or "").strip().lower():
        raise HTTPException(403, "This invite was sent to a different email address")

    existing = db.query(TeamMember).filter(
        TeamMember.team_id == invite.team_id,
        TeamMember.user_id == current_user.id,
    ).first()
    if existing:
        if claim_single_use_token(db, TeamInvite, token, "accepted") is not None:
            invite.accepted = 1
            db.commit()
        raise HTTPException(400, "You are already a member of this team")

    if claim_single_use_token(db, TeamInvite, token, "accepted") is None:
        raise invalid

    invite.accepted = 1
    db.add(TeamMember(team_id=invite.team_id, user_id=current_user.id, role="member"))
    try:
        db.commit()
    except IntegrityError:
        # Otra invitación/hilo creó la membresía primero: no duplicamos filas.
        db.rollback()
        db.execute(
            update(TeamInvite)
            .where(TeamInvite.id == invite.id, TeamInvite.accepted == 0)
            .values(accepted=1, token=None, token_hash=hash_token(token))
        )
        db.commit()
        raise HTTPException(400, "You are already a member of this team")

    return {"message": "You have joined the team!", "team_id": invite.team_id}


@router.post("/{team_id}/projects", response_model=TeamProjectOut, status_code=201)
def create_project(
    team_id: int,
    data: TeamProjectCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    # Solo el propietario del equipo puede administrar proyectos.
    assert_team_owner(db, team_id, current_user)
    project = TeamProject(name=data.name, description=data.description, team_id=team_id)
    db.add(project)
    db.commit()
    db.refresh(project)
    return project


@router.get("/{team_id}/projects", response_model=List[TeamProjectOut])
def list_projects(
    team_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    assert_team_member(db, team_id, current_user)
    return db.query(TeamProject).filter(TeamProject.team_id == team_id).all()
