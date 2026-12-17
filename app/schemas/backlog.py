from pydantic import BaseModel, ConfigDict, Field
from typing import Literal, Optional
from datetime import date

SprintStatus = Literal["planning", "active", "completed"]
ItemPriority = Literal["low", "medium", "high"]
ItemType = Literal["story", "bug", "task", "epic"]
ItemStatus = Literal["backlog", "todo", "in_progress", "done"]


class SprintCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    goal: Optional[str] = None
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    team_id: Optional[int] = None


class SprintUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    goal: Optional[str] = None
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    status: Optional[SprintStatus] = None
    team_id: Optional[int] = None


class SprintOut(BaseModel):
    id: int
    name: str
    goal: Optional[str] = None
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    status: str
    team_id: Optional[int] = None
    owner_id: int

    model_config = ConfigDict(from_attributes=True)


class BacklogItemCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: Optional[str] = None
    priority: ItemPriority = "medium"
    story_points: Optional[int] = Field(default=None, ge=0, le=100)
    sprint_id: Optional[int] = None
    team_id: Optional[int] = None
    assignee_id: Optional[int] = None
    labels: Optional[str] = None
    item_type: ItemType = "story"
    status: ItemStatus = "backlog"


class BacklogItemUpdate(BaseModel):
    title: Optional[str] = Field(default=None, min_length=1, max_length=200)
    description: Optional[str] = None
    priority: Optional[ItemPriority] = None
    story_points: Optional[int] = Field(default=None, ge=0, le=100)
    sprint_id: Optional[int] = None
    team_id: Optional[int] = None
    assignee_id: Optional[int] = None
    labels: Optional[str] = None
    item_type: Optional[ItemType] = None
    status: Optional[ItemStatus] = None


class BacklogItemOut(BaseModel):
    id: int
    title: str
    description: Optional[str] = None
    priority: str
    story_points: Optional[int] = None
    sprint_id: Optional[int] = None
    team_id: Optional[int] = None
    assignee_id: Optional[int] = None
    labels: Optional[str] = None
    item_type: str
    status: str
    owner_id: int

    model_config = ConfigDict(from_attributes=True)


class MoveToSprintRequest(BaseModel):
    sprint_id: Optional[int] = None
