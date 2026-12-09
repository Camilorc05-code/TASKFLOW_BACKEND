from sqlalchemy import Column, Integer, String, Date, ForeignKey
from sqlalchemy.orm import relationship
from app.db.database import Base

class Task(Base):
    __tablename__ = "tasks"

    id = Column(Integer, primary_key=True, index=True)
    title = Column(String, nullable=False)
    description = Column(String)

    status = Column(String, default="pending")
    priority = Column(String, default="medium")
    due_date = Column(Date, nullable=True)

    team_id = Column(Integer, ForeignKey("teams.id"), nullable=True)
    project_id = Column(
        Integer,
        ForeignKey("team_projects.id", ondelete="SET NULL"),
        nullable=True,
    )
    assigned_to = Column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    owner_id = Column(Integer, ForeignKey("users.id"))

    team = relationship("Team", back_populates="tasks")
