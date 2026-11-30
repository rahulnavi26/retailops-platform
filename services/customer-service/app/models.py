
from datetime import datetime
from sqlalchemy import String, DateTime, func
from sqlalchemy.orm import Mapped, mapped_column

from .database import Base


class Customer(Base):

    # Actual PostgreSQL table name
    __tablename__ = "customers"

    # Customer unique ID
    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
    )

    # Customer full name
    full_name: Mapped[str] = mapped_column(
        String(120),
        nullable=False,
    )

    # Email must be unique
    email: Mapped[str] = mapped_column(
        String(254),
        unique=True,
        index=True,
        nullable=False,
    )

    # Phone number is optional
    phone: Mapped[str | None] = mapped_column(
        String(30),
        nullable=True,
    )

    # Automatically record creation time
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
