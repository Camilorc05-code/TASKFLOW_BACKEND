import calendar as cal
import logging
from datetime import date as dt
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.auth.dependencies import get_current_user
from app.auth.permissions import (
    assert_team_member,
    assert_team_owner,
    get_membership,
    team_ids_for_user,
    validate_assignee_in_team,
)
from app.db.dependencies import get_db
from app.models.backlog import BacklogItem, Sprint
from app.models.task import Task
from app.models.user import User
from app.schemas.backlog import (
    BacklogItemCreate,
    BacklogItemOut,
    BacklogItemUpdate,
    MoveToSprintRequest,
    SprintCreate,
    SprintOut,
    SprintUpdate,
)

router = APIRouter(prefix="/backlog", tags=["backlog"])
logger = logging.getLogger("taskflow.backlog")


def _validate_dates(start_date, end_date):
    if start_date and end_date and end_date < start_date:
        raise HTTPException(400, "End date cannot be earlier than start date")


def _validate_sprint_for_team(db: Session, sprint_id: int | None, team_id: int | None, user: User) -> Sprint | None:
    if sprint_id is None:
        return None
    sprint = db.query(Sprint).filter(Sprint.id == sprint_id).first()
    if not sprint:
        raise HTTPException(400, "Sprint not found")
    if team_id is None:
        # Ítems personales solo pueden ir a sprints personales del mismo usuario.
        if sprint.team_id is not None or sprint.owner_id != user.id:
            raise HTTPException(400, "Sprint not found")
        return sprint
    if sprint.team_id != team_id:
        # Mismo detalle que un sprint inexistente: no revelamos su existencia.
        raise HTTPException(400, "Sprint not found")
    return sprint


def _validate_sprint_move(db: Session, sprint: Sprint, new_team_id: int | None, user: User) -> list[BacklogItem]:
    """
    Regla de negocio explícita: al mover un sprint, sus ítems se mueven con él.
    La operación solo continúa si el dueño del sprint y todos los responsables
    son válidos en el destino; de lo contrario se rechaza sin escribir nada.
    """
    if new_team_id == sprint.team_id:
        return []

    items = db.query(BacklogItem).filter(BacklogItem.sprint_id == sprint.id).all()
    for item in items:
        if item.assignee_id is None:
            continue
        if new_team_id is None:
            if item.assignee_id != user.id:
                raise HTTPException(400, "Personal sprint items can only be assigned to their owner")
        elif not get_membership(db, new_team_id, item.assignee_id):
            raise HTTPException(400, "Sprint has items assigned to users outside the target team")

    if new_team_id is None:
        if sprint.owner_id != user.id:
            raise HTTPException(400, "Only the sprint owner can move it to a personal sprint")
    elif not get_membership(db, new_team_id, sprint.owner_id):
        raise HTTPException(400, "Sprint owner is not a member of the target team")

    return items


def _visible_sprints_query(db: Session, user: User):
    team_ids = team_ids_for_user(db, user.id)
    q = db.query(Sprint)
    if team_ids:
        return q.filter(or_(Sprint.owner_id == user.id, Sprint.team_id.in_(team_ids)))
    return q.filter(Sprint.owner_id == user.id)


def _visible_items_query(db: Session, user: User):
    team_ids = team_ids_for_user(db, user.id)
    q = db.query(BacklogItem)
    if team_ids:
        return q.filter(or_(BacklogItem.owner_id == user.id, BacklogItem.team_id.in_(team_ids)))
    return q.filter(BacklogItem.owner_id == user.id)


def _get_visible_sprint(db: Session, sprint_id: int, user: User) -> Sprint:
    sprint = db.query(Sprint).filter(Sprint.id == sprint_id).first()
    if not sprint:
        raise HTTPException(404, "Sprint not found")
    if sprint.team_id is None:
        if sprint.owner_id != user.id:
            raise HTTPException(404, "Sprint not found")
        return sprint
    # Miembro puede ver; si no pertenece, ocultar existencia.
    if not get_membership(db, sprint.team_id, user.id):
        raise HTTPException(404, "Sprint not found")
    return sprint


def _get_visible_item(db: Session, item_id: int, user: User) -> BacklogItem:
    item = db.query(BacklogItem).filter(BacklogItem.id == item_id).first()
    if not item:
        raise HTTPException(404, "Item not found")
    if item.team_id is None:
        if item.owner_id != user.id:
            raise HTTPException(404, "Item not found")
        return item
    if not get_membership(db, item.team_id, user.id):
        raise HTTPException(404, "Item not found")
    return item


# ── sprints ───────────────────────────────────────────────────────────────
@router.post("/sprints", response_model=SprintOut, status_code=201)
def create_sprint(
    data: SprintCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    # Solo el propietario del equipo puede administrar sprints.
    if data.team_id is None:
        # Sprint personal: permitido para el usuario autenticado.
        pass
    else:
        assert_team_owner(db, data.team_id, current_user)
    _validate_dates(data.start_date, data.end_date)

    sprint = Sprint(**data.model_dump(), owner_id=current_user.id)
    db.add(sprint)
    db.commit()
    db.refresh(sprint)
    return sprint


@router.get("/sprints", response_model=List[SprintOut])
def list_sprints(
    team_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if team_id is not None:
        assert_team_member(db, team_id, current_user)
    q = _visible_sprints_query(db, current_user)
    if team_id is not None:
        q = q.filter(Sprint.team_id == team_id)
    return q.order_by(Sprint.created_at.desc()).all()


@router.get("/sprints/{sprint_id}", response_model=SprintOut)
def get_sprint(
    sprint_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return _get_visible_sprint(db, sprint_id, current_user)


@router.put("/sprints/{sprint_id}", response_model=SprintOut)
def update_sprint(
    sprint_id: int,
    data: SprintUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    sprint = db.query(Sprint).filter(Sprint.id == sprint_id).first()
    if not sprint:
        raise HTTPException(404, "Sprint not found")

    # Solo owner del recurso/equipo.
    if sprint.team_id is None:
        if sprint.owner_id != current_user.id:
            raise HTTPException(404, "Sprint not found")
    else:
        assert_team_owner(db, sprint.team_id, current_user)

    values = data.model_dump(exclude_unset=True)
    for field in ("name", "status"):
        if field in values and values[field] is None:
            values.pop(field)

    new_team_id = values.get("team_id", sprint.team_id)
    items_to_move: list[BacklogItem] = []
    if "team_id" in values:
        if new_team_id is not None:
            assert_team_owner(db, new_team_id, current_user)
        items_to_move = _validate_sprint_move(db, sprint, new_team_id, current_user)

    start_date = values.get("start_date", sprint.start_date)
    end_date = values.get("end_date", sprint.end_date)
    _validate_dates(start_date, end_date)

    for field, value in values.items():
        setattr(sprint, field, value)

    # Los ítems acompañan al sprint en la misma transacción.
    for item in items_to_move:
        item.team_id = new_team_id

    db.commit()
    db.refresh(sprint)
    return sprint


@router.delete("/sprints/{sprint_id}", status_code=204)
def delete_sprint(
    sprint_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    sprint = db.query(Sprint).filter(Sprint.id == sprint_id).first()
    if not sprint:
        raise HTTPException(404, "Sprint not found")
    if sprint.team_id is None:
        if sprint.owner_id != current_user.id:
            raise HTTPException(404, "Sprint not found")
    else:
        assert_team_owner(db, sprint.team_id, current_user)

    db.query(BacklogItem).filter(BacklogItem.sprint_id == sprint_id).update(
        {"sprint_id": None, "status": "backlog"},
        synchronize_session=False,
    )
    db.delete(sprint)
    db.commit()


# ── items ─────────────────────────────────────────────────────────────────
@router.post("/items", response_model=BacklogItemOut, status_code=201)
def create_item(
    data: BacklogItemCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if data.team_id is None:
        # Ítem personal.
        if data.assignee_id is not None and data.assignee_id != current_user.id:
            raise HTTPException(400, "Personal backlog items can only be assigned to yourself")
        _validate_sprint_for_team(db, data.sprint_id, None, current_user)
    else:
        # Solo el owner del equipo gestiona backlog.
        assert_team_owner(db, data.team_id, current_user)
        _validate_sprint_for_team(db, data.sprint_id, data.team_id, current_user)
        validate_assignee_in_team(db, data.assignee_id, data.team_id)

    item = BacklogItem(**data.model_dump(), owner_id=current_user.id)
    db.add(item)
    db.commit()
    db.refresh(item)
    return item


@router.get("/items", response_model=List[BacklogItemOut])
def list_items(
    sprint_id: Optional[int] = None,
    team_id: Optional[int] = None,
    unassigned_sprint: bool = False,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if team_id is not None:
        assert_team_member(db, team_id, current_user)
    if sprint_id is not None:
        _get_visible_sprint(db, sprint_id, current_user)

    q = _visible_items_query(db, current_user)
    if unassigned_sprint:
        q = q.filter(BacklogItem.sprint_id.is_(None))
    elif sprint_id is not None:
        q = q.filter(BacklogItem.sprint_id == sprint_id)
    if team_id is not None:
        q = q.filter(BacklogItem.team_id == team_id)
    return q.order_by(BacklogItem.created_at.desc()).all()


@router.get("/items/{item_id}", response_model=BacklogItemOut)
def get_item(
    item_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return _get_visible_item(db, item_id, current_user)


@router.put("/items/{item_id}", response_model=BacklogItemOut)
def update_item(
    item_id: int,
    data: BacklogItemUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    item = db.query(BacklogItem).filter(BacklogItem.id == item_id).first()
    if not item:
        raise HTTPException(404, "Item not found")

    if item.team_id is None:
        if item.owner_id != current_user.id:
            raise HTTPException(404, "Item not found")
    else:
        assert_team_owner(db, item.team_id, current_user)

    values = data.model_dump(exclude_unset=True)
    for field in ("title", "priority", "item_type", "status"):
        if field in values and values[field] is None:
            values.pop(field)

    new_team_id = values.get("team_id", item.team_id)
    if "team_id" in values:
        if new_team_id is None:
            # Mover a personal: limpiar relaciones de equipo incompatibles.
            values.setdefault("sprint_id", None)
            if "assignee_id" not in values and item.assignee_id != current_user.id:
                values["assignee_id"] = None
        else:
            assert_team_owner(db, new_team_id, current_user)
            if new_team_id != item.team_id:
                values.setdefault("sprint_id", None)
                values.setdefault("assignee_id", None)

    effective_team_id = values.get("team_id", item.team_id)
    effective_sprint_id = values.get("sprint_id", item.sprint_id)
    effective_assignee = values.get("assignee_id", item.assignee_id)

    if effective_team_id is None:
        _validate_sprint_for_team(db, effective_sprint_id, None, current_user)
        if effective_assignee is not None and effective_assignee != current_user.id:
            raise HTTPException(400, "Personal backlog items can only be assigned to yourself")
    else:
        # Validar sprint contra equipo efectivo.
        if "sprint_id" in values or ("team_id" in values and effective_team_id != item.team_id):
            _validate_sprint_for_team(db, effective_sprint_id, effective_team_id, current_user)
        if "assignee_id" in values or ("team_id" in values and effective_team_id != item.team_id):
            validate_assignee_in_team(db, effective_assignee, effective_team_id)

    for field, value in values.items():
        setattr(item, field, value)

    db.commit()
    db.refresh(item)
    return item


@router.patch("/items/{item_id}/move", response_model=BacklogItemOut)
def move_item_to_sprint(
    item_id: int,
    data: MoveToSprintRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    item = db.query(BacklogItem).filter(BacklogItem.id == item_id).first()
    if not item:
        raise HTTPException(404, "Item not found")
    if item.team_id is None:
        if item.owner_id != current_user.id:
            raise HTTPException(404, "Item not found")
        _validate_sprint_for_team(db, data.sprint_id, None, current_user)
    else:
        assert_team_owner(db, item.team_id, current_user)
        _validate_sprint_for_team(db, data.sprint_id, item.team_id, current_user)

    item.sprint_id = data.sprint_id
    item.status = "backlog" if data.sprint_id is None else "todo"
    db.commit()
    db.refresh(item)
    return item


@router.delete("/items/{item_id}", status_code=204)
def delete_item(
    item_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    item = db.query(BacklogItem).filter(BacklogItem.id == item_id).first()
    if not item:
        raise HTTPException(404, "Item not found")
    if item.team_id is None:
        if item.owner_id != current_user.id:
            raise HTTPException(404, "Item not found")
    else:
        assert_team_owner(db, item.team_id, current_user)
    db.delete(item)
    db.commit()


# ── calendar ──────────────────────────────────────────────────────────────
@router.get("/calendar")
def get_calendar_events(
    year: int,
    month: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    first_day = dt(year, month, 1)
    last_day = dt(year, month, cal.monthrange(year, month)[1])
    team_ids = team_ids_for_user(db, current_user.id)

    sprint_q = db.query(Sprint).filter(
        Sprint.start_date <= last_day,
        Sprint.end_date >= first_day,
    )
    if team_ids:
        sprint_q = sprint_q.filter(or_(Sprint.owner_id == current_user.id, Sprint.team_id.in_(team_ids)))
    else:
        sprint_q = sprint_q.filter(Sprint.owner_id == current_user.id)
    sprints = sprint_q.all()

    sprint_events = [
        {
            "id": f"sprint-{s.id}",
            "type": "sprint",
            "title": s.name,
            "start": str(s.start_date),
            "end": str(s.end_date),
            "status": s.status,
            "goal": s.goal,
        }
        for s in sprints if s.start_date and s.end_date
    ]

    task_events = []
    try:
        task_q = db.query(Task).filter(Task.due_date >= first_day, Task.due_date <= last_day)
        if team_ids:
            task_q = task_q.filter(or_(Task.owner_id == current_user.id, Task.team_id.in_(team_ids)))
        else:
            task_q = task_q.filter(Task.owner_id == current_user.id)
        tasks = task_q.all()
        task_events = [
            {
                "id": f"task-{t.id}",
                "type": "task",
                "title": t.title,
                "date": str(t.due_date),
                "status": t.status,
                "priority": t.priority,
            }
            for t in tasks
        ]
    except Exception:
        logger.exception("No se pudieron cargar las tareas del calendario")

    backlog_events = []
    for s in sprints:
        item_q = db.query(BacklogItem).filter(BacklogItem.sprint_id == s.id)
        if s.team_id is None:
            item_q = item_q.filter(BacklogItem.owner_id == current_user.id)
        else:
            item_q = item_q.filter(BacklogItem.team_id == s.team_id)
        for item in item_q.all():
            backlog_events.append({
                "id": f"backlog-{item.id}",
                "type": "backlog_item",
                "title": item.title,
                "date": str(s.end_date) if s.end_date else None,
                "sprint_id": s.id,
                "sprint_name": s.name,
                "priority": item.priority,
                "item_type": item.item_type,
                "story_points": item.story_points,
                "status": item.status,
            })

    return {"year": year, "month": month, "events": sprint_events + task_events + backlog_events}
