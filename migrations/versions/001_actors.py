"""Actor identities and initial fixture positions."""

from alembic import op

revision = "001"
down_revision = None


def upgrade():
    op.execute("CREATE EXTENSION IF NOT EXISTS postgis")
    op.execute("""
    CREATE TABLE actors (
      id uuid PRIMARY KEY,
      role text NOT NULL CHECK(role IN ('customer','restaurant','rider','admin')),
      capacity integer,
      position geography(Point,4326),
      last_seen timestamptz,
      created_at timestamptz NOT NULL DEFAULT now(),
      CHECK ((role='rider' AND capacity IS NOT NULL AND capacity>0)
          OR (role<>'rider' AND capacity IS NULL))
    )
    """)
    op.execute(
        "CREATE INDEX rider_geo ON actors USING gist(position) WHERE role='rider'"
    )


def downgrade():
    op.drop_table("actors")
