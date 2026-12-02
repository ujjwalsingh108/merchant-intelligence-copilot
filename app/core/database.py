# SQLAlchemy connection pooling for Postgres

from sqlalchemy import create_engine
from app.core.config import settings

# Convert the Pydantic PostgresDsn to a string for SQLAlchemy
# SQLAlchemy expects 'postgresql://' to use the default psycopg2 driver
db_url = str(settings.DATABASE_URL)

# Create a synchronous engine with connection pooling
# Pool_pre_ping=True is a "Senior" move: it tests the connection before executing a query,
# preventing the app from crashing if the database restarted in the background.
engine = create_engine(
    db_url, 
    pool_pre_ping=True, 
    pool_size=10, 
    max_overflow=20
)

def get_db_connection():
    """
    Dependency to yield a database connection.
    Used for executing raw SQL safely.
    """
    with engine.connect() as connection:
        yield connection