from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator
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


class InviteRegistrationRequest(BaseModel):
    """Registro desde un enlace de invitación.

    No incluye `email`: el correo se obtiene exclusivamente de la invitación
    almacenada en la base de datos para impedir apropiarse de otro destinatario.
    """
    token: str = Field(min_length=10, max_length=256)
    username: str = Field(min_length=3, max_length=50)
    password: str = Field(min_length=6, max_length=128)

    @field_validator("username")
    @classmethod
    def normalize_username(cls, value: str) -> str:
        value = value.strip()
        if len(value) < 3:
            raise ValueError("Username must be at least 3 characters")
        return value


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
