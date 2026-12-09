"""add project_id and assigned_to to tasks

Revision ID: 8b1f2c3d4e5f
Revises: 5e6d761172f5
Create Date: 2026-12-08 20:40:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '8b1f2c3d4e5f'
down_revision: Union[str, Sequence[str], None] = '5e6d761172f5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('tasks', sa.Column('project_id', sa.Integer(), nullable=True))
    op.add_column('tasks', sa.Column('assigned_to', sa.Integer(), nullable=True))
    op.create_foreign_key(
        'fk_tasks_project_id', 'tasks', 'team_projects',
        ['project_id'], ['id'], ondelete='SET NULL',
    )
    op.create_foreign_key(
        'fk_tasks_assigned_to', 'tasks', 'users',
        ['assigned_to'], ['id'], ondelete='SET NULL',
    )


def downgrade() -> None:
    op.drop_constraint('fk_tasks_assigned_to', 'tasks', type_='foreignkey')
    op.drop_constraint('fk_tasks_project_id', 'tasks', type_='foreignkey')
    op.drop_column('tasks', 'assigned_to')
    op.drop_column('tasks', 'project_id')
