import os
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

# Locate the Payment Service directory.
SERVICE_DIR = Path(__file__).resolve().parents[1]

# Load database configuration.
load_dotenv(SERVICE_DIR / ".env")

DATABASE_URL = os.getenv("DATABASE_URL")

if not DATABASE_URL:
    raise RuntimeError("DATABASE_URL is not configured")


# Create PostgreSQL database engine.
engine = create_engine(
    DATABASE_URL,
    pool_pre_ping=True,
)


# Create database sessions.
SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    autocommit=False,
)


# Base class for SQLAlchemy models.
class Base(DeclarativeBase):
    pass


# FastAPI database session dependency.
def get_db():
    db = SessionLocal()

    try:
        yield db
    finally:
        db.close()
