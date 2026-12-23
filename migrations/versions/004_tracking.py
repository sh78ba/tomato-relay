"""Notify gateways after committed status, payment, assignment or GPS changes."""

from alembic import op

revision = "004"
down_revision = "003"


def upgrade():
    op.execute("""
    CREATE FUNCTION tomato_notify() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF TG_TABLE_NAME='orders' THEN
        PERFORM pg_notify('tomato_tracking', NEW.id::text);
      ELSE
        PERFORM pg_notify('tomato_tracking', id::text) FROM orders
          WHERE rider_id=NEW.id AND status IN ('READY','PICKED_UP');
      END IF;
      RETURN NEW;
    END $$""")
    op.execute("""CREATE TRIGGER order_changed AFTER UPDATE OF status,rider_id,paid_at
        ON orders FOR EACH ROW EXECUTE FUNCTION tomato_notify()""")
    op.execute("""CREATE TRIGGER rider_moved AFTER UPDATE OF position,last_seen
        ON actors FOR EACH ROW WHEN (NEW.role='rider') EXECUTE FUNCTION tomato_notify()""")


def downgrade():
    op.execute("DROP TRIGGER rider_moved ON actors")
    op.execute("DROP TRIGGER order_changed ON orders")
    op.execute("DROP FUNCTION tomato_notify()")
