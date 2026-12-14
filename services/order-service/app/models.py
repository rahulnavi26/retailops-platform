from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import (
    CHAR,
    JSON,
    Column,
    DateTime,
    Numeric,
    String,
    Text,
)

from app.database import Base


# Order database table
class Order(Base):
    __tablename__ = "orders"

    # Unique order identifier
    id = Column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid4()),
    )

    # Prevents duplicate orders when clients retry requests
    idempotency_key = Column(
        String(120),
        unique=True,
        index=True,
        nullable=False,
    )

    # Customer information snapshot
    customer_id = Column(String(36), nullable=False)
    customer_email = Column(String(254), nullable=False)

    # Product and price snapshots stored as JSON
    items = Column(JSON, nullable=False)

    # Total order amount
    total_amount = Column(Numeric(12, 2), nullable=False)

    # Currency defaults to INR
    currency = Column(
        CHAR(3),
        nullable=False,
        default="INR",
    )

    # Initial order status
    status = Column(
        String(40),
        nullable=False,
        default="PROCESSING",
    )

    # Reference returned by Payment Service
    payment_id = Column(String(36), nullable=True)

    # Order creation timestamp
    created_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )


# Transactional outbox database table
class OutboxEvent(Base):
    __tablename__ = "outbox_events"

    # Unique event identifier
    id = Column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid4()),
    )

    # Event name, for example ORDER_CONFIRMED
    event_type = Column(String(80), nullable=False)

    # Related order identifier
    aggregate_id = Column(
        String(36),
        nullable=False,
        index=True,
    )

    # Event information stored as JSON
    payload = Column(JSON, nullable=False)

    # Event creation timestamp
    created_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )

    # NULL means the event is waiting to be published
    published_at = Column(
        DateTime(timezone=True),
        nullable=True,
    )

    # Stores publication errors for diagnostics
    last_error = Column(Text, nullable=True)
