"""Create private Client–Therapist conversations and messages."""

from alembic import op
import sqlalchemy as sa

revision = "0003_chat_messaging"
down_revision = "0002_auth_attempt_buckets"
branch_labels = None
depends_on = None

BIGINT = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade():
    op.create_table(
        "conversations",
        sa.Column("id", BIGINT, sa.Identity(always=False), primary_key=True),
        sa.Column("client_id", BIGINT, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("therapist_id", BIGINT, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("client_id", "therapist_id", name="uq_conversation_participants"),
        sa.CheckConstraint("client_id <> therapist_id", name="ck_conversations_distinct_participants"),
    )
    op.create_index("ix_conversations_therapist_id", "conversations", ["therapist_id"])
    op.create_table(
        "messages",
        sa.Column("id", BIGINT, sa.Identity(always=False), primary_key=True),
        sa.Column("conversation_id", BIGINT, sa.ForeignKey("conversations.id"), nullable=False),
        sa.Column("sender_id", BIGINT, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("length(body) BETWEEN 1 AND 5000", name="ck_messages_body_length"),
    )
    op.create_index("ix_messages_conversation_id_id", "messages", ["conversation_id", "id"])


def downgrade():
    op.drop_index("ix_messages_conversation_id_id", table_name="messages")
    op.drop_table("messages")
    op.drop_index("ix_conversations_therapist_id", table_name="conversations")
    op.drop_table("conversations")
