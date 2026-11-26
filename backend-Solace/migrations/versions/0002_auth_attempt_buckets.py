"""Create the bounded authentication attempt counters."""

from alembic import op
import sqlalchemy as sa

revision = "0002_auth_attempt_buckets"
down_revision = "0001_active_schema"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "auth_attempt_buckets",
        sa.Column("bucket", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("window_id", sa.BigInteger(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.CheckConstraint("bucket BETWEEN -2 AND 131071", name="ck_auth_attempt_bucket_range"),
        sa.CheckConstraint("window_id >= 0 AND attempts BETWEEN 1 AND 300", name="ck_auth_attempt_counter"),
    )


def downgrade():
    op.drop_table("auth_attempt_buckets")
