from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.team_member import Team, TeamMember, TeamProject
from app.models.task import Task
from app.models.user import User


def get_team(db: Session, team_id: int) -> Team:
    team = db.query(Team).filter(Team.id == team_id).first()
    if not team:
        raise HTTPException(404, "Team not found")
    return team


def get_membership(db: Session, team_id: int, user_id: int):
    return db.query(TeamMember).filter(
        TeamMember.team_id == team_id,
        TeamMember.user_id == user_id,
    ).first()


def is_team_owner(team: Team, user: User) -> bool:
    return team.owner_id == user.id


def assert_team_member(db: Session, team_id: int, user: User) -> Team:
    """
    Recurso de equipo por ID: un externo no debe distinguir 'no existe' de
    'existe pero no pertenece'. Ambos casos son 404.
    """
    team = get_team(db, team_id)
    if not get_membership(db, team_id, user.id):
        raise HTTPException(404, "Team not found")
    return team


def assert_team_owner(
    db: Session,
    team_id: int,
    user: User,
    *,
    hide_foreign: bool = True,
) -> Team:
    """
    Un miembro sin permisos recibe 403. Por defecto, un usuario que no
    pertenece al equipo recibe 404 para no revelar su existencia.
    """
    team = get_team(db, team_id)
    if not get_membership(db, team_id, user.id):
        if hide_foreign:
            raise HTTPException(404, "Team not found")
        raise HTTPException(403, "Only the team owner can perform this action")
    if not is_team_owner(team, user):
        raise HTTPException(403, "Only the team owner can perform this action")
    return team


def team_ids_for_user(db: Session, user_id: int) -> list[int]:
    return [
        row[0]
        for row in db.query(TeamMember.team_id)
        .filter(TeamMember.user_id == user_id)
        .all()
    ]


def get_project_in_team(db: Session, project_id: int, team_id: int) -> TeamProject:
    project = db.query(TeamProject).filter(TeamProject.id == project_id).first()
    if not project or project.team_id != team_id:
        raise HTTPException(404, "Project not found")
    return project


def validate_assignee_in_team(db: Session, assignee_id: int | None, team_id: int):
    if assignee_id is None:
        return None
    assignee = db.query(User).filter(User.id == assignee_id).first()
    if not assignee or not get_membership(db, team_id, assignee_id):
        raise HTTPException(400, "Assignee must be a member of the team")
    return assignee


def assert_task_action(db: Session, task: Task, user: User, action: str):
    """action: 'view' | 'edit' | 'delete'."""
    if task.team_id is None:
        if task.owner_id != user.id:
            raise HTTPException(404, "Task not found")
        return None

    team = get_team(db, task.team_id)
    membership = get_membership(db, task.team_id, user.id)
    if not membership:
        # No revelamos la existencia de tareas de otros equipos.
        raise HTTPException(404, "Task not found")

    if action == "view":
        return team

    if is_team_owner(team, user):
        return team

    # Miembro: solo sus propias tareas asignadas.
    if task.assigned_to != user.id:
        raise HTTPException(403, "You can only modify tasks assigned to you")
    return team
