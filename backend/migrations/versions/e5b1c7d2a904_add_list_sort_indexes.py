"""Add composite indexes for the activity and notification lists (F-25)

Both lists filter by one owner and sort newest first:
- activity: WHERE organization_id = ? ORDER BY created_at DESC
- notifications: WHERE recipient_membership_id = ? ORDER BY created_at DESC

Without these, Postgres read every matching row and sorted it for each
page. Additive only: nothing is dropped. Built CONCURRENTLY so that a
live database keeps accepting writes to these tables while they build.

Revision ID: e5b1c7d2a904
Revises: d7e3a9c41f58
Create Date: 2026-12-27 00:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'e5b1c7d2a904'
down_revision = 'd7e3a9c41f58'
branch_labels = None
depends_on = None


def upgrade():
    with op.get_context().autocommit_block():
        op.create_index(
            'ix_activity_logs_org_created_at',
            'activity_logs',
            ['organization_id', sa.text('created_at DESC')],
            postgresql_concurrently=True,
            if_not_exists=True,
        )
        op.create_index(
            'ix_notifications_recipient_created_at',
            'notifications',
            ['recipient_membership_id', sa.text('created_at DESC')],
            postgresql_concurrently=True,
            if_not_exists=True,
        )


def downgrade():
    with op.get_context().autocommit_block():
        op.drop_index('ix_notifications_recipient_created_at', table_name='notifications',
                      postgresql_concurrently=True, if_exists=True)
        op.drop_index('ix_activity_logs_org_created_at', table_name='activity_logs',
                      postgresql_concurrently=True, if_exists=True)
