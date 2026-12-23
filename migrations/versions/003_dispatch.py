"""Timed offers and active rider load."""

from alembic import op

revision = "003"
down_revision = "002"


def upgrade():
    op.execute("ALTER TABLE actors ADD COLUMN demo_id uuid")
    op.execute("""
    CREATE TABLE offers(
      id uuid PRIMARY KEY,
      order_id uuid NOT NULL REFERENCES orders,
      rider_id uuid NOT NULL REFERENCES actors,
      status text NOT NULL DEFAULT 'PENDING' CHECK(status IN ('PENDING','ACCEPTED','EXPIRED','CANCELLED')),
      offered_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      expires_at timestamptz NOT NULL DEFAULT clock_timestamp()+interval '30 seconds'
    )""")
    op.execute(
        "CREATE UNIQUE INDEX one_pending ON offers(order_id) WHERE status='PENDING'"
    )
    op.execute(
        "CREATE UNIQUE INDEX one_accepted ON offers(order_id) WHERE status='ACCEPTED'"
    )
    op.execute(
        "CREATE INDEX offer_history ON offers(order_id,rider_id,expires_at DESC)"
    )
    op.execute(
        "CREATE INDEX pending_load ON offers(rider_id,expires_at) WHERE status='PENDING'"
    )
    op.execute(
        "CREATE INDEX active_load ON orders(rider_id) WHERE status IN ('READY','PICKED_UP')"
    )


def downgrade():
    op.execute("DROP INDEX active_load")
    op.drop_table("offers")
    op.execute("ALTER TABLE actors DROP COLUMN demo_id")
