from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from typing import List, Optional
import logging

from app.db.dependencies import get_db
from app.auth.dependencies import get_current_user
from app.models.user import User
from app.models.backlog import Sprint, BacklogItem
from app.models.team_member import TeamMember
from app.schemas.backlog import (
    SprintCreate, SprintUpdate, SprintOut,
    BacklogItemCreate, BacklogItemUpdate, BacklogItemOut,
    MoveToSprintRequest,
)

router = APIRouter(prefix="/backlog", tags=["backlog"])
logger = logging.getLogger("taskflow.backlog")


# ── helpers ───────────────────────────────────────────────────────────────
def _assert_team_access(db: Session, user: User, team_id):
    if team_id is None:
        return
    member = db.query(TeamMember).filter(
        TeamMember.team_id == team_id,
        TeamMember.user_id == user.id,
    ).first()
    if not member:
        raise HTTPException(403, "You are not a member of this team")


def _get_owned_sprint(db: Session, sprint_id: int, user: User, status_code: int = 404) -> Sprint:
    sprint = db.query(Sprint).filter(
        Sprint.id == sprint_id,
        Sprint.owner_id == user.id,
    ).first()
    if not sprint:
        raise HTTPException(status_code, "Sprint not found")
    return sprint


def _validate_dates(start_date, end_date):
    if start_date and end_date and end_date < start_date:
        raise HTTPException(400, "End date cannot be earlier than start date")


def _validate_assignee(db: Session, assignee_id, team_id):
    if assignee_id is None:
        return
    assignee = db.query(User).filter(User.id == assignee_id).first()
    if not assignee:
        raise HTTPException(400, "Assignee not found")
    if team_id is not None:
        member = db.query(TeamMember).filter(
            TeamMember.team_id == team_id,
            TeamMember.user_id == assignee_id,
        ).first()
        if not member:
            raise HTTPException(400, "Assignee must be a member of the team")


# ── sprints ───────────────────────────────────────────────────────────────
@router.post("/sprints", response_model=SprintOut, status_code=201)
def create_sprint(
    data: SprintCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _assert_team_access(db, current_user, data.team_id)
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
    q = db.query(Sprint).filter(Sprint.owner_id == current_user.id)
    if team_id:
        q = q.filter(Sprint.team_id == team_id)
    return q.order_by(Sprint.created_at.desc()).all()


@router.get("/sprints/{sprint_id}", response_model=SprintOut)
def get_sprint(
    sprint_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    sprint = _get_owned_sprint(db, sprint_id, current_user)
    return sprint


@router.put("/sprints/{sprint_id}", response_model=SprintOut)
def update_sprint(
    sprint_id: int,
    data: SprintUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    sprint = _get_owned_sprint(db, sprint_id, current_user)
    values = data.model_dump(exclude_unset=True)

    # Estos campos son obligatorios en la base de datos.
    for field in ("name", "status"):
        if field in values and values[field] is None:
            values.pop(field)

    if "team_id" in values:
        _assert_team_access(db, current_user, values["team_id"])

    start_date = values.get("start_date", sprint.start_date)
    end_date = values.get("end_date", sprint.end_date)
    _validate_dates(start_date, end_date)

    for field, value in values.items():
        setattr(sprint, field, value)

    db.commit()
    db.refresh(sprint)
    return sprint


@router.delete("/sprints/{sprint_id}", status_code=204)
def delete_sprint(
    sprint_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    sprint = _get_owned_sprint(db, sprint_id, current_user)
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
    _assert_team_access(db, current_user, data.team_id)
    if data.sprint_id is not None:
        _get_owned_sprint(db, data.sprint_id, current_user, status_code=400)
    _validate_assignee(db, data.assignee_id, data.team_id)

    item = BacklogItem(**data.model_dump(), owner_id=current_user.id)
    db.add(item)
    db.commit()
    db.refresh(item)
    return item


@router.get("/items", response_model=List[BacklogItemOut])
def list_items(
    sprint_id: Optional[int] = None,
    team_id:   Optional[int] = None,
    unassigned_sprint: bool = False,   # True = only items with no sprint (pure backlog)
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    q = db.query(BacklogItem).filter(BacklogItem.owner_id == current_user.id)
    if unassigned_sprint:
        q = q.filter(BacklogItem.sprint_id.is_(None))
    elif sprint_id is not None:
        q = q.filter(BacklogItem.sprint_id == sprint_id)
    if team_id:
        q = q.filter(BacklogItem.team_id == team_id)
    return q.order_by(BacklogItem.created_at.desc()).all()


@router.get("/items/{item_id}", response_model=BacklogItemOut)
def get_item(
    item_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    item = db.query(BacklogItem).filter(
        BacklogItem.id == item_id,
        BacklogItem.owner_id == current_user.id
    ).first()
    if not item:
        raise HTTPException(404, "Item not found")
    return item


@router.put("/items/{item_id}", response_model=BacklogItemOut)
def update_item(
    item_id: int,
    data: BacklogItemUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    item = db.query(BacklogItem).filter(
        BacklogItem.id == item_id,
        BacklogItem.owner_id == current_user.id,
    ).first()
    if not item:
        raise HTTPException(404, "Item not found")

    values = data.model_dump(exclude_unset=True)

    # Campos NOT NULL: ignoramos nulls explícitos para no romper la fila.
    for field in ("title", "priority", "item_type", "status"):
        if field in values and values[field] is None:
            values.pop(field)

    if "sprint_id" in values and values["sprint_id"] is not None:
        _get_owned_sprint(db, values["sprint_id"], current_user, status_code=400)
    if "team_id" in values:
        _assert_team_access(db, current_user, values["team_id"])

    team_id = values.get("team_id", item.team_id)
    if "assignee_id" in values:
        _validate_assignee(db, values["assignee_id"], team_id)

    # Si cambia el equipo, el sprint actual no puede quedar en otro equipo.
    sprint_id = values.get("sprint_id", item.sprint_id)
    if sprint_id is not None and "team_id" in values:
        sprint = _get_owned_sprint(db, sprint_id, current_user)
        if sprint.team_id is not None and sprint.team_id != team_id:
            raise HTTPException(400, "Sprint belongs to a different team")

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
    item = db.query(BacklogItem).filter(
        BacklogItem.id == item_id,
        BacklogItem.owner_id == current_user.id,
    ).first()
    if not item:
        raise HTTPException(404, "Item not found")

    if data.sprint_id is not None:
        sprint = _get_owned_sprint(db, data.sprint_id, current_user, status_code=400)
        if item.team_id is not None and sprint.team_id is not None and item.team_id != sprint.team_id:
            raise HTTPException(400, "Sprint belongs to a different team")

    item.sprint_id = data.sprint_id
    item.status    = "backlog" if data.sprint_id is None else "todo"
    db.commit()
    db.refresh(item)
    return item


@router.delete("/items/{item_id}", status_code=204)
def delete_item(
    item_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    item = db.query(BacklogItem).filter(
        BacklogItem.id == item_id,
        BacklogItem.owner_id == current_user.id,
    ).first()
    if not item:
        raise HTTPException(404, "Item not found")
    db.delete(item)
    db.commit()


# ── calendar ──────────────────────────────────────────────────────────────
@router.get("/calendar")
def get_calendar_events(
    year:  int,
    month: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    from datetime import date as dt
    import calendar as cal

    first_day = dt(year, month, 1)
    last_day  = dt(year, month, cal.monthrange(year, month)[1])

    # Sprints que se superponen con este mes
    sprints = db.query(Sprint).filter(
        Sprint.owner_id == current_user.id,
        Sprint.start_date <= last_day,
        Sprint.end_date   >= first_day,
    ).all()

    sprint_events = [
        {
            "id":    f"sprint-{s.id}",
            "type":  "sprint",
            "title": s.name,
            "start": str(s.start_date),
            "end":   str(s.end_date),
            "status": s.status,
            "goal":  s.goal,
        }
        for s in sprints if s.start_date and s.end_date
    ]

    task_events = []
    try:
        from app.models.task import Task
        tasks = db.query(Task).filter(
            Task.owner_id == current_user.id,
            Task.due_date >= first_day,
            Task.due_date <= last_day,
        ).all()
        task_events = [
            {
                "id":       f"task-{t.id}",
                "type":     "task",
                "title":    t.title,
                "date":     str(t.due_date),
                "status":   t.status,
                "priority": t.priority,
            }
            for t in tasks
        ]
    except Exception:
        logger.exception("No se pudieron cargar las tareas del calendario")

    backlog_events = []
    for s in sprints:
        items = db.query(BacklogItem).filter(
            BacklogItem.sprint_id == s.id,
            BacklogItem.owner_id == current_user.id,
        ).all()
        for item in items:
            backlog_events.append({
                "id":           f"backlog-{item.id}",
                "type":         "backlog_item",
                "title":        item.title,
                "date":         str(s.end_date) if s.end_date else None,
                "sprint_id":    s.id,
                "sprint_name":  s.name,
                "priority":     item.priority,
                "item_type":    item.item_type,
                "story_points": item.story_points,
                "status":       item.status,
            })

    return {
        "year":   year,
        "month":  month,
        "events": sprint_events + task_events + backlog_events,
    }
