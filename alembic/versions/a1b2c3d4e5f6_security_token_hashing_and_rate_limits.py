"""security: hash de tokens, versión JWT y rate limits

Fase 1 aditiva:
- guarda hashes SHA-256 de los tokens pendientes;
- mantiene el token original solo para filas legacy;
- agrega token_version para revocar JWT por usuario;
- crea el contador de rate limit en base de datos.

La bajada no puede reconstruir tokens en texto plano: las filas creadas con
la fase 1 quedan inutilizables con el código anterior. `downgrade()` falla
explícitamente en lugar de destruir hashes, versiones o contadores. Para
volver a una revisión anterior es necesario restaurar desde backup.
"""
from typing import Sequence, Union

import hashlib
from alembic import op
import sqlalchemy as sa


revision: str = 'a1b2c3d4e5f6'
down_revision: Union[str, Sequence[str], None] = '8b1f2c3d4e5f'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


TOKEN_TABLES = (
    ('team_invites', 'uq_team_invites_token_hash'),
    ('password_reset_tokens', 'uq_password_reset_tokens_token_hash'),
)

MEMBERSHIP_CONSTRAINT = 'uq_team_member_team_user'


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode('utf-8')).hexdigest()


def _is_sqlite() -> bool:
    return op.get_bind().dialect.name == 'sqlite'


def _ensure_unique_memberships() -> None:
    duplicated = op.get_bind().execute(
        sa.text(
            "SELECT team_id, user_id FROM team_members "
            "GROUP BY team_id, user_id HAVING COUNT(*) > 1"
        )
    ).fetchall()
    if duplicated:
        raise RuntimeError(
            "No se puede crear uq_team_member_team_user: hay membresías "
            "duplicadas en team_members. Revíselas manualmente antes de "
            "aplicar esta migración; no se eliminarán filas automáticamente."
        )


def _backfill_token_hashes() -> None:
    connection = op.get_bind()
    for table, _ in TOKEN_TABLES:
        rows = connection.execute(
            sa.text(f"SELECT id, token FROM {table} "
                    "WHERE token IS NOT NULL AND token_hash IS NULL")
        ).fetchall()
        for row in rows:
            connection.execute(
                sa.text(f"UPDATE {table} SET token_hash = :digest WHERE id = :id"),
                {'digest': _digest(row.token), 'id': row.id},
            )


def upgrade() -> None:
    op.add_column(
        'users',
        sa.Column('token_version', sa.Integer(), nullable=False, server_default='0'),
    )

    for table, constraint in TOKEN_TABLES:
        if _is_sqlite():
            # SQLite no soporta ADD CONSTRAINT: se reconstruye la tabla.
            with op.batch_alter_table(table, recreate='always') as batch_op:
                batch_op.add_column(sa.Column('token_hash', sa.String(length=64), nullable=True))
                batch_op.create_unique_constraint(constraint, ['token_hash'])
                batch_op.alter_column('token', existing_type=sa.String(), nullable=True)
        else:
            op.add_column(table, sa.Column('token_hash', sa.String(length=64), nullable=True))

    _backfill_token_hashes()

    if not _is_sqlite():
        for table, constraint in TOKEN_TABLES:
            op.create_unique_constraint(constraint, table, ['token_hash'])
            op.alter_column(table, 'token', existing_type=sa.String(), nullable=True)

    _ensure_unique_memberships()
    if _is_sqlite():
        with op.batch_alter_table('team_members', recreate='always') as batch_op:
            batch_op.create_unique_constraint(
                MEMBERSHIP_CONSTRAINT, ['team_id', 'user_id']
            )
    else:
        op.create_unique_constraint(
            MEMBERSHIP_CONSTRAINT, 'team_members', ['team_id', 'user_id']
        )

    op.create_table(
        'rate_limit_events',
        sa.Column('id', sa.Integer(), primary_key=True, nullable=False),
        sa.Column('scope', sa.String(length=40), nullable=False),
        sa.Column('subject_hash', sa.String(length=64), nullable=False),
        sa.Column('window_start', sa.DateTime(), nullable=False),
        sa.Column('count', sa.Integer(), nullable=False, server_default='0'),
        sa.UniqueConstraint('scope', 'subject_hash', 'window_start', name='uq_rate_limit_window'),
    )
    op.create_index('ix_rate_limit_events_id', 'rate_limit_events', ['id'], unique=False)
    op.create_index('ix_rate_limit_events_scope', 'rate_limit_events', ['scope'], unique=False)
    op.create_index('ix_rate_limit_events_subject_hash', 'rate_limit_events', ['subject_hash'], unique=False)
    op.create_index('ix_rate_limit_events_window_start', 'rate_limit_events', ['window_start'], unique=False)


def downgrade() -> None:
    raise RuntimeError(
        "Downgrade de a1b2c3d4e5f6 no soportado: eliminaría token_hash, "
        "token_version y rate_limit_events, dejando los tokens creados con "
        "esta revisión irrecuperables. Restaurá la base desde backup; no se "
        "ejecutará una bajada destructiva automáticamente."
    )
