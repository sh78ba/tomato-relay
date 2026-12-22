"""Durable orders, transition history, payment receipts and dispatch queue."""

from alembic import op

revision = "002"
down_revision = "001"


def upgrade():
    op.execute("""
    CREATE TABLE orders (
      id uuid PRIMARY KEY,
      customer_id uuid NOT NULL REFERENCES actors,
      restaurant_id uuid NOT NULL REFERENCES actors,
      rider_id uuid REFERENCES actors,
      total bigint NOT NULL CHECK (total > 0),
      dropoff jsonb NOT NULL,
      idempotency_key text NOT NULL,
      status text NOT NULL DEFAULT 'PLACED' CHECK (status IN
        ('PLACED','ACCEPTED','READY','PICKED_UP','DELIVERED','CANCELLED')),
      created_at timestamptz NOT NULL DEFAULT now(),
      paid_at timestamptz,
      CHECK (status IN ('PLACED','CANCELLED') OR paid_at IS NOT NULL),
      CHECK (status NOT IN ('PICKED_UP','DELIVERED') OR rider_id IS NOT NULL),
      UNIQUE(customer_id,idempotency_key)
    )
    """)
    op.execute("CREATE INDEX restaurant_queue ON orders(restaurant_id,created_at DESC)")
    op.execute("CREATE INDEX customer_orders ON orders(customer_id,created_at DESC)")
    op.execute("""
    CREATE TABLE order_events (
      seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
      order_id uuid NOT NULL REFERENCES orders,
      kind text NOT NULL,
      actor_id uuid REFERENCES actors,
      occurred_at timestamptz NOT NULL DEFAULT clock_timestamp()
    )""")
    op.execute("CREATE INDEX event_history ON order_events(order_id,seq)")
    op.execute("""
    CREATE TABLE payment_events (
      event_id text PRIMARY KEY,
      order_id uuid NOT NULL UNIQUE REFERENCES orders,
      amount bigint NOT NULL CHECK (amount > 0),
      received_at timestamptz NOT NULL DEFAULT clock_timestamp()
    )""")
    op.execute("""
    CREATE TABLE dispatch_jobs (
      order_id uuid PRIMARY KEY REFERENCES orders,
      due_at timestamptz,
      attempts integer NOT NULL DEFAULT 0
    )""")
    op.execute(
        "CREATE INDEX due_jobs ON dispatch_jobs(due_at) WHERE due_at IS NOT NULL"
    )


def downgrade():
    for table in ("dispatch_jobs", "payment_events", "order_events", "orders"):
        op.drop_table(table)
