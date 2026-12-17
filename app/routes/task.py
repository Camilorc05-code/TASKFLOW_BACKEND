from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.auth.dependencies import get_current_user
from app.auth.permissions import (
    assert_task_action,
    assert_team_member,
    assert_team_owner,
    get_project_in_team,
    team_ids_for_user,
    validate_assignee_in_team,
)
from app.db.dependencies import get_db
from app.models.task import Task
from app.models.user import User
from app.schemas.task import TaskCreate, TaskUpdate

router = APIRouter(prefix="/tasks")


# Campos que un miembro (no owner) puede cambiar sobre su propia tarea asignada.
MEMBER_EDITABLE_FIELDS = {"title", "description", "status", "priority", "due_date"}
# Campos que implican relaciones/estructura y solo puede tocar el owner.
OWNER_ONLY_FIELDS = {"team_id", "project_id", "assigned_to"}


def _visible_tasks(db: Session, user: User):
    team_ids = team_ids_for_user(db, user.id)
    query = db.query(Task)
    if team_ids:
        return query.filter(or_(Task.owner_id == user.id, Task.team_id.in_(team_ids)))
    return query.filter(Task.owner_id == user.id)


def _get_visible_task(db: Session, task_id: int, user: User) -> Task:
    task = db.query(Task).filter(Task.id == task_id).first()
    if not task:
        raise HTTPException(404, "Task not found")
    assert_task_action(db, task, user, "view")
    return task


def _validate_personal_assignee(user: User, assigned_to: int | None):
    if assigned_to is None:
        return
    if assigned_to != user.id:
        raise HTTPException(400, "Personal tasks can only be assigned to yourself")


def _validate_project_for_team(db: Session, project_id: int | None, team_id: int | None):
    if project_id is None:
        return
    if team_id is None:
        raise HTTPException(400, "Project does not belong to the selected team")
    get_project_in_team(db, project_id, team_id)


@router.post("/")
def create_task(
    task: TaskCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    team_id = task.team_id

    if team_id is not None:
        # Cualquier miembro del equipo puede crear tareas.
        team = assert_team_member(db, team_id, current_user)
        is_owner = team.owner_id == current_user.id
        # Los miembros pueden asignar la tarea solo a sí mismos o dejarla sin asignar.
        if not is_owner and task.assigned_to not in (None, current_user.id):
            raise HTTPException(403, "Members can only assign tasks to themselves")
        _validate_project_for_team(db, task.project_id, team_id)
        validate_assignee_in_team(db, task.assigned_to, team_id)
    else:
        # Tarea personal: solo se permite asignársela a uno mismo.
        _validate_personal_assignee(current_user, task.assigned_to)
        _validate_project_for_team(db, task.project_id, None)

    new_task = Task(
        title=task.title,
        description=task.description,
        team_id=team_id,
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
    if team_id is not None:
        # Evita filtrar/descubrir equipos ajenos.
        assert_team_member(db, team_id, current_user)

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
    task = db.query(Task).filter(Task.id == task_id).first()
    if not task:
        raise HTTPException(404, "Task not found")
    assert_task_action(db, task, user=current_user, action="edit")

    values = updated_task.model_dump(exclude_unset=True)

    # Campos NOT NULL: ignoramos nulls explícitos.
    for field in ("title", "status", "priority"):
        if field in values and values[field] is None:
            values.pop(field)

    if task.team_id is not None:
        team = assert_team_member(db, task.team_id, current_user)
        is_owner = team.owner_id == current_user.id

        # Un miembro solo puede editar sus tareas asignadas y solo campos seguros.
        if not is_owner:
            forbidden = set(values) - MEMBER_EDITABLE_FIELDS
            if forbidden:
                raise HTTPException(403, "You can only modify the content/status of tasks assigned to you")
            # Defensa adicional: aunque no venga en el payload, nunca tocar relaciones.
            for rel in OWNER_ONLY_FIELDS:
                if rel in values:
                    raise HTTPException(403, "Only the team owner can modify task assignments or team relations")
        else:
            # Owner: validar relaciones destino antes de persistir.
            new_team_id = values.get("team_id", task.team_id)
            if "team_id" in values:
                if new_team_id is None:
                    # Pasar una tarea de equipo a personal solo lo permite el owner actual
                    # y la tarea queda bajo su propiedad personal.
                    values.setdefault("project_id", None)
                    # Si no se especifica asignado, conservarlo solo si es el owner.
                    if "assigned_to" not in values and task.assigned_to != current_user.id:
                        values["assigned_to"] = None
                else:
                    # Mover entre equipos requiere ser owner del equipo destino.
                    assert_team_owner(db, new_team_id, current_user)
                    if new_team_id != task.team_id:
                        values.setdefault("project_id", None)
                        values.setdefault("assigned_to", None)

            effective_team_id = values.get("team_id", task.team_id)
            effective_project_id = values.get("project_id", task.project_id)
            effective_assignee = values.get("assigned_to", task.assigned_to)

            if effective_team_id is None:
                _validate_personal_assignee(current_user, effective_assignee)
                if effective_project_id is not None:
                    raise HTTPException(400, "Personal tasks cannot belong to a team project")
            else:
                if "project_id" in values or ("team_id" in values and effective_team_id != task.team_id):
                    _validate_project_for_team(db, effective_project_id, effective_team_id)
                if "assigned_to" in values or ("team_id" in values and effective_team_id != task.team_id):
                    validate_assignee_in_team(db, effective_assignee, effective_team_id)
    else:
        # Tarea personal: solo el dueño (ya validado por assert_task_action).
        if "team_id" in values and values["team_id"] is not None:
            new_team_id = values["team_id"]
            assert_team_owner(db, new_team_id, current_user)
            _validate_project_for_team(db, values.get("project_id"), new_team_id)
            validate_assignee_in_team(db, values.get("assigned_to"), new_team_id)
        else:
            # Mantenerla personal.
            if "project_id" in values and values["project_id"] is not None:
                raise HTTPException(400, "Personal tasks cannot belong to a team project")
            if "assigned_to" in values:
                _validate_personal_assignee(current_user, values["assigned_to"])
            # No permitir inyectar team_id None + project inconsistente por otros medios.
            if "team_id" in values:
                values["team_id"] = None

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
    task = db.query(Task).filter(Task.id == task_id).first()
    if not task:
        raise HTTPException(404, "Task not found")
    assert_task_action(db, task, user=current_user, action="delete")

    db.delete(task)
    db.commit()
    return {"message": "Task deleted"}
