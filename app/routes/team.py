from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session
from typing import List
import os
import secrets
from datetime import datetime, timedelta

from app.db.dependencies import get_db
from app.auth.dependencies import get_current_user
from app.models.user import User
from app.models.task import Task
from app.models.team_member import Team
from app.models.team_member import TeamMember, TeamInvite, TeamProject
from app.models.backlog import BacklogItem
from app.schemas.team import (
    TeamCreate, TeamOut, TeamMemberOut,
    TeamInviteRequest, TeamInviteOut,
    TeamProjectCreate, TeamProjectOut,
)
from app.utils.email_service import send_team_invite_email

router = APIRouter(prefix="/teams", tags=["teams"])


# ── helpers ───────────────────────────────────────────────────────────────
def _get_team_or_404(db, team_id):
    team = db.query(Team).filter(Team.id == team_id).first()
    if not team:
        raise HTTPException(404, "Team not found")
    return team

def _assert_owner(team, current_user):
    if team.owner_id != current_user.id:
        raise HTTPException(403, "Only the team owner can perform this action")

def _assert_member(db, team_id, user_id):
    m = db.query(TeamMember).filter(
        TeamMember.team_id == team_id,
        TeamMember.user_id == user_id,
    ).first()
    if not m:
        raise HTTPException(403, "You are not a member of this team")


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
    team_ids    = [m.team_id for m in memberships]
    return db.query(Team).filter(Team.id.in_(team_ids)).all()


@router.get("/{team_id}", response_model=TeamOut)
def get_team(
    team_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    team = _get_team_or_404(db, team_id)
    _assert_member(db, team_id, current_user.id)
    return team


@router.delete("/{team_id}", status_code=204)
def delete_team(
    team_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    team = _get_team_or_404(db, team_id)
    _assert_owner(team, current_user)

    # Las tareas del equipo sobreviven al borrado, pero quedan sin equipo/proyecto.
    db.query(Task).filter(Task.team_id == team_id).update(
        {"team_id": None, "project_id": None},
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
    _get_team_or_404(db, team_id)
    _assert_member(db, team_id, current_user.id)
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
    team = _get_team_or_404(db, team_id)
    if team.owner_id != current_user.id and current_user.id != user_id:
        raise HTTPException(403, "Not authorized")
    if user_id == team.owner_id:
        raise HTTPException(400, "Cannot remove the team owner")
    m = db.query(TeamMember).filter(
        TeamMember.team_id == team_id,
        TeamMember.user_id == user_id,
    ).first()
    if m:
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
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    team = _get_team_or_404(db, team_id)
    _assert_owner(team, current_user)

    email = data.email.strip().lower()

    # Si el email ya es miembro del equipo, rechazar
    existing_user = db.query(User).filter(func.lower(User.email) == email).first()
    if existing_user:
        already = db.query(TeamMember).filter(
            TeamMember.team_id == team_id,
            TeamMember.user_id == existing_user.id,
        ).first()
        if already:
            raise HTTPException(400, "This user is already a member of the team")

    # Cancelar invitaciones pendientes anteriores para este email
    db.query(TeamInvite).filter(
        TeamInvite.team_id  == team_id,
        func.lower(TeamInvite.email) == email,
        TeamInvite.accepted == 0,
    ).update({"accepted": 2}, synchronize_session=False)

    # Crear nueva invitación
    token = secrets.token_urlsafe(32)
    invite = TeamInvite(team_id=team_id, email=email, token=token)
    db.add(invite)
    db.commit()

    # Enviar email (no bloquea aunque falle)
    email_sent = send_team_invite_email(
        to_email=email,
        team_name=team.name,
        invite_token=token,
        inviter_name=current_user.username,
    )

    # No se devuelve el token en la respuesta: el enlace viaja solo por email.
    return {
        "message": f"Invitation sent to {email}",
        "email_sent": email_sent,
        "needs_register": existing_user is None,
        "team_name": team.name,
    }


@router.get("/{team_id}/invites", response_model=List[TeamInviteOut])
def list_invites(
    team_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    team = _get_team_or_404(db, team_id)
    _assert_owner(team, current_user)
    return db.query(TeamInvite).filter(
        TeamInvite.team_id  == team_id,
        TeamInvite.accepted == 0,
    ).order_by(TeamInvite.created_at.desc()).all()


@router.delete("/{team_id}/invites/{invite_id}", status_code=204)
def cancel_invite(
    team_id:   int,
    invite_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    team = _get_team_or_404(db, team_id)
    _assert_owner(team, current_user)
    invite = db.query(TeamInvite).filter(
        TeamInvite.id      == invite_id,
        TeamInvite.team_id == team_id,
    ).first()
    if not invite:
        raise HTTPException(404, "Invite not found")
    db.delete(invite)
    db.commit()


INVITE_TOKEN_EXPIRE_HOURS = int(os.getenv("INVITE_TOKEN_EXPIRE_HOURS", "72"))


def _invite_is_expired(invite: TeamInvite) -> bool:
    # Un token sin fecha de creación no se considera válido.
    if not invite.created_at:
        return True
    return (datetime.utcnow() - invite.created_at) > timedelta(hours=INVITE_TOKEN_EXPIRE_HOURS)


@router.post("/invites/accept", status_code=200)
def accept_invite(
    token: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    invite = db.query(TeamInvite).filter(
        TeamInvite.token == token,
        TeamInvite.accepted == 0,
    ).first()
    if not invite:
        raise HTTPException(400, "Invalid, expired, or already used invite token")

    if _invite_is_expired(invite):
        invite.accepted = 2
        db.commit()
        raise HTTPException(400, "Invalid, expired, or already used invite token")

    # La invitación solo puede aceptarla la persona con ese email.
    if (current_user.email or "").strip().lower() != (invite.email or "").strip().lower():
        raise HTTPException(403, "This invite was sent to a different email address")

    existing = db.query(TeamMember).filter(
        TeamMember.team_id == invite.team_id,
        TeamMember.user_id == current_user.id,
    ).first()
    if existing:
        invite.accepted = 1
        db.commit()
        raise HTTPException(400, "You are already a member of this team")

    db.add(TeamMember(team_id=invite.team_id, user_id=current_user.id, role="member"))
    invite.accepted = 1
    db.commit()
    return {"message": "You have joined the team!", "team_id": invite.team_id}


@router.post("/{team_id}/projects", response_model=TeamProjectOut, status_code=201)
def create_project(
    team_id: int,
    data: TeamProjectCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _assert_member(db, team_id, current_user.id)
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
    _assert_member(db, team_id, current_user.id)
    return db.query(TeamProject).filter(TeamProject.team_id == team_id).all()
