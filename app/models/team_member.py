from sqlalchemy import Column, Integer, String, ForeignKey, DateTime, Text, UniqueConstraint
from sqlalchemy.orm import relationship
from app.db.database import Base
from app.utils.datetime_utils import utcnow


class Team(Base):
    __tablename__ = "teams"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)

    description = Column(String, nullable=True)
    owner_id = Column(Integer, nullable=False)

    tasks = relationship("Task", back_populates="team")
    
class TeamMember(Base):
    __tablename__ = "team_members"
    __table_args__ = (
        UniqueConstraint("team_id", "user_id", name="uq_team_member_team_user"),
    )

    id = Column(Integer, primary_key=True, index=True)
    team_id = Column(Integer, ForeignKey("teams.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    role = Column(String, default="member")  # "owner" | "member"
    joined_at = Column(DateTime, default=utcnow)


class TeamInvite(Base):
    __tablename__ = "team_invites"
    __table_args__ = (
        UniqueConstraint("token_hash", name="uq_team_invites_token_hash"),
    )

    id = Column(Integer, primary_key=True, index=True)
    team_id = Column(Integer, ForeignKey("teams.id", ondelete="CASCADE"), nullable=False)
    email = Column(String, nullable=False)
    # Fase 1: el texto plano se conserva solo para tokens legacy.
    token = Column(String, unique=True, nullable=True)
    token_hash = Column(String(64), nullable=True)
    created_at = Column(DateTime, default=utcnow)
    accepted = Column(Integer, default=0)  # 0=pending, 1=accepted


class TeamProject(Base):
    __tablename__ = "team_projects"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)
    description = Column(Text, nullable=True)
    team_id = Column(Integer, ForeignKey("teams.id", ondelete="CASCADE"), nullable=False)
    created_at = Column(DateTime, default=utcnow)


class PasswordResetToken(Base):
    __tablename__ = "password_reset_tokens"
    __table_args__ = (
        UniqueConstraint("token_hash", name="uq_password_reset_tokens_token_hash"),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    # Fase 1: el texto plano se conserva solo para tokens legacy.
    token = Column(String, unique=True, nullable=True)
    token_hash = Column(String(64), nullable=True)
    created_at = Column(DateTime, default=utcnow)
    used = Column(Integer, default=0)
