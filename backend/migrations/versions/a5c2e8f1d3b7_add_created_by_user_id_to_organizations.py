"""add created_by_user_id to organizations

Records which account created each organization, for the per-user
organization cap (MAX_ORGANIZATIONS_PER_USER) and the weekly AI job's
fair-share order. Existing organizations are backfilled from their
earliest Owner membership - the creator, for every organization made
through POST /organizations, which always makes its creator the first
Owner.

Revision ID: a5c2e8f1d3b7
Revises: c4e1a7b9d2f3
Create Date: 2026-12-25 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'a5c2e8f1d3b7'
down_revision = 'c4e1a7b9d2f3'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('organizations', sa.Column('created_by_user_id', sa.UUID(), nullable=True))
    op.create_index(
        op.f('ix_organizations_created_by_user_id'), 'organizations', ['created_by_user_id'], unique=False
    )
    op.create_foreign_key(
        op.f('fk_organizations_created_by_user_id_users'),
        'organizations',
        'users',
        ['created_by_user_id'],
        ['id'],
        ondelete='SET NULL',
    )
    op.execute(
        """
        UPDATE organizations AS o
        SET created_by_user_id = first_owner.user_id
        FROM (
            SELECT DISTINCT ON (organization_id) organization_id, user_id
            FROM memberships
            WHERE role = 'owner'
            ORDER BY organization_id, joined_at ASC, id ASC
        ) AS first_owner
        WHERE first_owner.organization_id = o.id
        """
    )


def downgrade():
    op.drop_constraint(op.f('fk_organizations_created_by_user_id_users'), 'organizations', type_='foreignkey')
    op.drop_index(op.f('ix_organizations_created_by_user_id'), table_name='organizations')
    op.drop_column('organizations', 'created_by_user_id')
