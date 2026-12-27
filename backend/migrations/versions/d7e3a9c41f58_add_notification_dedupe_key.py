"""add notification dedupe key

F-07: scheduled reminders (deadline approaching, task overdue, invoice
overdue) must be sent once, however often the hourly sweep runs or
retries. `dedupe_key` names the reminder (for example
`task_overdue:<task id>:<due date>`); a partial unique index on
(recipient, dedupe_key) makes a second insert a no-op. Event
notifications leave it NULL and are unaffected. Additive only: no
existing row or column changes.

Revision ID: d7e3a9c41f58
Revises: b8d4f2a6c913
Create Date: 2026-12-27 17:00:00.000000

"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = 'd7e3a9c41f58'
down_revision = 'b8d4f2a6c913'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('notifications', schema=None) as batch_op:
        batch_op.add_column(sa.Column('dedupe_key', sa.String(length=200), nullable=True))
    op.create_index(
        'uq_notifications_recipient_dedupe_key',
        'notifications',
        ['recipient_membership_id', 'dedupe_key'],
        unique=True,
        postgresql_where=sa.text('dedupe_key IS NOT NULL'),
    )


def downgrade():
    op.drop_index('uq_notifications_recipient_dedupe_key', table_name='notifications')
    with op.batch_alter_table('notifications', schema=None) as batch_op:
        batch_op.drop_column('dedupe_key')
