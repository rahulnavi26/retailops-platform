from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import Column, DateTime, String, Text

from app.database import Base


class Notification(Base):
    __tablename__ = "notifications"

    # Unique notification identifier
    id = Column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid4()),
    )

    # Unique RabbitMQ event ID for duplicate prevention
    event_id = Column(
        String(36),
        unique=True,
        nullable=False,
        index=True,
    )

    # Related order identifier
    order_id = Column(
        String(36),
        nullable=False,
        index=True,
    )

    # Customer email snapshot from the order event
    recipient = Column(
        String(254),
        nullable=False,
    )

    # Notification content
    message = Column(
        Text,
        nullable=False,
    )

    # Notification recording status
    status = Column(
        String(20),
        nullable=False,
        default="RECORDED",
    )

    # UTC creation timestamp
    created_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )
