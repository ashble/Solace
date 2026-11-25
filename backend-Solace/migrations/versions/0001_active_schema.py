"""Create the active Solace PostgreSQL schema."""

from alembic import op
import sqlalchemy as sa

revision = "0001_active_schema"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "users",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("email", sa.Text(), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("role IN ('client', 'therapist', 'admin')", name="ck_users_role"),
        sa.CheckConstraint("status IN ('active', 'pending', 'suspended', 'flagged')", name="ck_users_status"),
    )
    op.create_index("uq_users_email_lower", "users", [sa.text("lower(email)")], unique=True)
    op.create_table(
        "account_profiles",
        sa.Column("user_id", sa.BigInteger(), sa.ForeignKey("users.id"), primary_key=True),
        sa.Column("data", sa.Text(), nullable=False),
    )
    op.create_table(
        "appointments",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("client", sa.Text(), nullable=False),
        sa.Column("client_email", sa.Text(), server_default="client@solace.com", nullable=False),
        sa.Column("therapist", sa.Text(), nullable=False),
        sa.Column("date", sa.Text(), nullable=False),
        sa.Column("time", sa.Text(), nullable=False),
        sa.Column("session_type", sa.Text(), server_default="Online consultation", nullable=False),
        sa.Column("status", sa.Text(), server_default="Pending", nullable=False),
        sa.Column("notes", sa.Text(), server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("client_id", sa.BigInteger(), sa.ForeignKey("users.id")),
        sa.Column("therapist_id", sa.BigInteger(), sa.ForeignKey("users.id")),
        sa.CheckConstraint("status IN ('Pending', 'Confirmed', 'Completed', 'Cancelled')",
                           name="ck_appointments_status"),
    )
    op.create_index("appointments_client", "appointments", ["client_id", "date"])
    op.create_index("appointments_therapist", "appointments", ["therapist_id", "date"])
    op.create_index(
        "uq_appointments_confirmed_slot", "appointments", ["therapist_id", "date", "time"], unique=True,
        postgresql_where=sa.text("status = 'Confirmed' AND client_id IS NOT NULL"),
    )
    op.create_index(
        "uq_appointments_pending_request", "appointments", ["client_id", "therapist_id", "date", "time"],
        unique=True, postgresql_where=sa.text("status = 'Pending'"),
    )


def downgrade():
    op.drop_table("appointments")
    op.drop_table("account_profiles")
    op.drop_table("users")
