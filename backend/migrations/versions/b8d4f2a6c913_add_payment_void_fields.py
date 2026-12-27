"""add payment void fields

F-03 (decision D2): a payment can be voided with a required reason. The
row is kept; these columns record who voided it, when and why. All three
are nullable and set together (check constraint). Additive only: no
existing row or column changes.

Revision ID: b8d4f2a6c913
Revises: 3c9e5b7a1d42
Create Date: 2026-12-27 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = 'b8d4f2a6c913'
down_revision = '3c9e5b7a1d42'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('payments', schema=None) as batch_op:
        batch_op.add_column(sa.Column('voided_at', sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column('voided_by', sa.UUID(), nullable=True))
        batch_op.add_column(sa.Column('void_reason', sa.String(length=500), nullable=True))
        batch_op.create_foreign_key(
            'fk_payments_voided_by_organization_id',
            'memberships',
            ['voided_by', 'organization_id'],
            ['id', 'organization_id'],
        )
        batch_op.create_check_constraint(
            op.f('ck_payments_void_fields_together'),
            "(voided_at IS NULL AND voided_by IS NULL AND void_reason IS NULL)"
            " OR (voided_at IS NOT NULL AND voided_by IS NOT NULL AND void_reason IS NOT NULL)",
        )


def downgrade():
    with op.batch_alter_table('payments', schema=None) as batch_op:
        batch_op.drop_constraint(op.f('ck_payments_void_fields_together'), type_='check')
        batch_op.drop_constraint('fk_payments_voided_by_organization_id', type_='foreignkey')
        batch_op.drop_column('void_reason')
        batch_op.drop_column('voided_by')
        batch_op.drop_column('voided_at')
