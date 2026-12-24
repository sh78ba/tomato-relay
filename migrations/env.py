import os

from alembic import context
from dotenv import load_dotenv
from sqlalchemy import create_engine, make_url

load_dotenv()
url = make_url(os.getenv("DATABASE_URL_UNPOOLED") or os.environ["DATABASE_URL"]).set(
    drivername="postgresql+psycopg"
)
with create_engine(url).connect() as connection:
    context.configure(connection=connection)
    with context.begin_transaction():
        context.run_migrations()
