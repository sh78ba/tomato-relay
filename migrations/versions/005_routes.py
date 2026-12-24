"""Track expanded searches and expose compatible two-stop routes."""

from alembic import op

revision = "005"
down_revision = "004"


def upgrade():
    op.execute("ALTER TABLE offers ADD COLUMN surge boolean NOT NULL DEFAULT false")
    op.execute(
        "CREATE INDEX ready_demand ON orders(restaurant_id) WHERE status='READY' AND rider_id IS NULL"
    )
    op.execute("""
      CREATE FUNCTION drop_point(point jsonb) RETURNS geography
      LANGUAGE sql IMMUTABLE STRICT AS $$
        SELECT ST_SetSRID(ST_MakePoint((point->>'lng')::float8,(point->>'lat')::float8),4326)::geography
      $$""")
    op.execute("""
      CREATE VIEW paired_stops AS
      SELECT a.id AS order_id,b.id AS companion_id,b.dropoff AS other_stop,
          CASE WHEN (a.created_at,a.id)<(b.created_at,b.id) THEN 1 ELSE 2 END AS stop_number
      FROM orders a JOIN orders b ON a.rider_id=b.rider_id AND a.id<>b.id
         AND a.restaurant_id=b.restaurant_id
      JOIN actors r ON a.rider_id=r.id AND r.capacity=2
      WHERE a.status IN ('READY','PICKED_UP') AND b.status IN ('READY','PICKED_UP')
        AND ST_DWithin(drop_point(a.dropoff),drop_point(b.dropoff),1000)
    """)


def downgrade():
    op.execute("DROP VIEW paired_stops")
    op.execute("DROP FUNCTION drop_point(jsonb)")
    op.execute("DROP INDEX ready_demand")
    op.execute("ALTER TABLE offers DROP COLUMN surge")
