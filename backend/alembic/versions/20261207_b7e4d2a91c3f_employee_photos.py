"""employee photos

Adds employees.photo_filename: where a profile photo is stored (see app/services/photos.py).

Revision ID: b7e4d2a91c3f
Revises: a1c5e8d94b27
Create Date: 2026-12-07 12:00:00.000000+00:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'b7e4d2a91c3f'
down_revision: Union[str, Sequence[str], None] = 'a1c5e8d94b27'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('employees', sa.Column('photo_filename', sa.String(length=80), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('employees') as batch:
        batch.drop_column('photo_filename')
