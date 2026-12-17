from typing import Literal, Optional
from datetime import date

from pydantic import BaseModel, ConfigDict, Field

TaskStatus = Literal["todo", "in_progress", "done"]
TaskPriority = Literal["low", "medium", "high"]


class TaskCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: Optional[str] = None
    status: TaskStatus = "todo"
    priority: TaskPriority = "medium"
    team_id: Optional[int] = None
    project_id: Optional[int] = None
    assigned_to: Optional[int] = None
    due_date: Optional[date] = None


class TaskUpdate(BaseModel):
    title: Optional[str] = Field(default=None, min_length=1, max_length=200)
    description: Optional[str] = None
    status: Optional[TaskStatus] = None
    priority: Optional[TaskPriority] = None
    team_id: Optional[int] = None
    project_id: Optional[int] = None
    assigned_to: Optional[int] = None
    due_date: Optional[date] = None


class TaskOut(BaseModel):
    id: int
    title: str
    description: Optional[str] = None
    status: str
    priority: str
    team_id: Optional[int] = None
    project_id: Optional[int] = None
    assigned_to: Optional[int] = None
    owner_id: int
    due_date: Optional[date] = None

    model_config = ConfigDict(from_attributes=True)
