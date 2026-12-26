"""store organization logos as uploaded images; retire the logo URL

Security report findings F4/F16: invoice PDFs fetched the organization's
logo URL on every render. Logos are now uploaded once and stored here.

- Creates organization_logos (one row per organization, bytes + metadata).
- Renames organizations.logo -> organizations.legacy_logo_url. The old
  value is kept, read-only, so owners can see what they had set; it is
  never rendered or fetched again, and no URL is fetched by this
  migration. Owners must re-upload their logo (Settings > Organization).

Revision ID: 3c9e5b7a1d42
Revises: a5c2e8f1d3b7
Create Date: 2026-12-25 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = '3c9e5b7a1d42'
down_revision = 'a5c2e8f1d3b7'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('organization_logos',
    sa.Column('organization_id', sa.UUID(), nullable=False),
    sa.Column('content_type', sa.String(length=32), nullable=False),
    sa.Column('data', sa.LargeBinary(), nullable=False),
    sa.Column('byte_size', sa.Integer(), nullable=False),
    sa.Column('width', sa.Integer(), nullable=False),
    sa.Column('height', sa.Integer(), nullable=False),
    sa.Column('sha256', sa.String(length=64), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("content_type IN ('image/png', 'image/jpeg')", name=op.f('ck_organization_logos_content_type_allowed')),
    sa.CheckConstraint('byte_size > 0', name=op.f('ck_organization_logos_byte_size_positive')),
    sa.ForeignKeyConstraint(['organization_id'], ['organizations.id'], name=op.f('fk_organization_logos_organization_id_organizations'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('organization_id', name=op.f('pk_organization_logos'))
    )
    with op.batch_alter_table('organizations', schema=None) as batch_op:
        batch_op.alter_column('logo', new_column_name='legacy_logo_url', existing_type=sa.String(length=2048), existing_nullable=True)


def downgrade():
    # Uploaded logo images are dropped; the legacy URL text goes back to
    # the old column (it was never changed by the upgrade).
    with op.batch_alter_table('organizations', schema=None) as batch_op:
        batch_op.alter_column('legacy_logo_url', new_column_name='logo', existing_type=sa.String(length=2048), existing_nullable=True)
    op.drop_table('organization_logos')
