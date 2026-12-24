"""Shared rate buckets for stateless function instances."""

from alembic import op

revision = "006"
down_revision = "005"


def upgrade():
    op.execute("""CREATE TABLE request_buckets (
        scope text NOT NULL, identity text NOT NULL,
        tokens double precision NOT NULL, touched timestamptz NOT NULL,
        PRIMARY KEY(scope,identity))""")
    op.execute("CREATE INDEX expired_buckets ON request_buckets(touched)")


def downgrade():
    op.drop_table("request_buckets")
