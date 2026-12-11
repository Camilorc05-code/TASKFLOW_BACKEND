from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.schemas.task import TaskCreate, TaskUpdate
from app.models.task import Task
from app.models.team_member import TeamMember, TeamProject
from app.db.dependencies import get_db
from app.auth.dependencies import get_current_user
from app.models.user import User

router = APIRouter(prefix="/tasks")


# ── helpers ───────────────────────────────────────────────────────────────
def _team_ids(db: Session, user_id: int):
    return [
        row[0]
        for row in db.query(TeamMember.team_id)
        .filter(TeamMember.user_id == user_id)
        .all()
    ]


def _assert_team_access(db: Session, user: User, team_id):
    """El usuario solo puede tocar tareas de equipos a los que pertenece."""
    if team_id is None:
        return
    member = db.query(TeamMember).filter(
        TeamMember.team_id == team_id,
        TeamMember.user_id == user.id,
    ).first()
    if not member:
        raise HTTPException(403, "You are not a member of this team")


def _validate_assignee(db: Session, user: User, assigned_to, team_id):
    if assigned_to is None:
        return
    assignee = db.query(User).filter(User.id == assigned_to).first()
    if not assignee:
        raise HTTPException(400, "Assignee not found")
    if assigned_to == user.id:
        return
    if team_id is None:
        raise HTTPException(400, "Assign the task to a team before assigning another user")
    member = db.query(TeamMember).filter(
        TeamMember.team_id == team_id,
        TeamMember.user_id == assigned_to,
    ).first()
    if not member:
        raise HTTPException(400, "Assignee must be a member of the team")


def _validate_project(db: Session, project_id, team_id):
    if project_id is None:
        return
    project = db.query(TeamProject).filter(TeamProject.id == project_id).first()
    if not project:
        raise HTTPException(400, "Project not found")
    if team_id is None or project.team_id != team_id:
        raise HTTPException(400, "Project does not belong to the selected team")


def _visible_tasks(db: Session, user: User):
    team_ids = _team_ids(db, user.id)
    query = db.query(Task)
    if team_ids:
        return query.filter(or_(Task.owner_id == user.id, Task.team_id.in_(team_ids)))
    return query.filter(Task.owner_id == user.id)


def _get_visible_task(db: Session, task_id: int, user: User) -> Task:
    task = _visible_tasks(db, user).filter(Task.id == task_id).first()
    if not task:
        raise HTTPException(404, "Task not found")
    return task


# ── endpoints ─────────────────────────────────────────────────────────────
@router.post("/")
def create_task(
    task: TaskCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    _assert_team_access(db, current_user, task.team_id)
    _validate_assignee(db, current_user, task.assigned_to, task.team_id)
    _validate_project(db, task.project_id, task.team_id)

    new_task = Task(
        title=task.title,
        description=task.description,
        team_id=task.team_id,
        project_id=task.project_id,
        assigned_to=task.assigned_to,
        status=task.status,
        priority=task.priority,
        due_date=task.due_date,
        owner_id=current_user.id
    )
    db.add(new_task)
    db.commit()
    db.refresh(new_task)
    return new_task


@router.get("/")
def get_tasks(
    status: str = Query(None),
    priority: str = Query(None),
    team_id: int = Query(None),
    search: str = Query(None),
    skip: int = 0,
    limit: int = Query(500, ge=1, le=1000),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    query = _visible_tasks(db, current_user)

    if status:
        query = query.filter(Task.status == status)
    if priority:
        query = query.filter(Task.priority == priority)
    if team_id is not None:
        query = query.filter(Task.team_id == team_id)
    if search:
        query = query.filter(Task.title.ilike(f"%{search}%"))

    return query.order_by(Task.id.desc()).offset(skip).limit(limit).all()


@router.get("/{task_id}")
def get_task(
    task_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    return _get_visible_task(db, task_id, current_user)


@router.put("/{task_id}")
def update_task(
    task_id: int,
    updated_task: TaskUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    task = _get_visible_task(db, task_id, current_user)
    values = updated_task.model_dump(exclude_unset=True)

    # Campos NOT NULL: ignoramos nulls explícitos.
    for field in ("title", "status", "priority"):
        if field in values and values[field] is None:
            values.pop(field)

    new_team_id = values.get("team_id", task.team_id)
    if "team_id" in values:
        _assert_team_access(db, current_user, new_team_id)
        # Al mover la tarea a otro equipo, proyecto y asignado anteriores
        # dejarían de ser válidos. Se limpian salvo que el cliente los envíe.
        if new_team_id != task.team_id:
            values.setdefault("project_id", None)
            values.setdefault("assigned_to", None)
    if "assigned_to" in values:
        _validate_assignee(db, current_user, values["assigned_to"], new_team_id)
    if "project_id" in values:
        _validate_project(db, values["project_id"], new_team_id)

    for field, value in values.items():
        setattr(task, field, value)

    db.commit()
    db.refresh(task)
    return task


@router.delete("/{task_id}")
def delete_task(
    task_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    task = _get_visible_task(db, task_id, current_user)

    db.delete(task)
    db.commit()
    return {"message": "Task deleted"}
