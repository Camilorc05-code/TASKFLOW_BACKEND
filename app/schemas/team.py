from pydantic import BaseModel, ConfigDict, EmailStr, Field
from typing import Optional
from datetime import datetime


class TeamCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: Optional[str] = Field(default=None, max_length=1000)


class TeamOut(BaseModel):
    id: int
    name: str
    description: Optional[str] = None
    owner_id: int

    model_config = ConfigDict(from_attributes=True)


class TeamMemberOut(BaseModel):
    id: int
    username: str
    email: str
    role: str

    model_config = ConfigDict(from_attributes=True)


class TeamInviteRequest(BaseModel):
    email: EmailStr


class TeamInviteOut(BaseModel):
    id: int
    email: str
    team_id: int
    accepted: int          # 0=pending, 1=accepted, 2=cancelled
    created_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


class TeamProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: Optional[str] = Field(default=None, max_length=1000)


class TeamProjectOut(BaseModel):
    id: int
    name: str
    description: Optional[str] = None
    team_id: int

    model_config = ConfigDict(from_attributes=True)
