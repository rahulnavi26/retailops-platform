from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import (
    CHAR,
    CheckConstraint,
    Column,
    DateTime,
    Numeric,
    String,
    UniqueConstraint,
)

from app.database import Base


class Payment(Base):
    __tablename__ = "payments"

    __table_args__ = (
        # One payment record per order.
        UniqueConstraint(
            "order_id",
            name="uq_payments_order_id",
        ),
        # Prevent duplicate payment requests.
        UniqueConstraint(
            "idempotency_key",
            name="uq_payments_idempotency_key",
        ),
        # Payment amount must be positive.
        CheckConstraint(
            "amount > 0",
            name="ck_payments_amount_positive",
        ),
        # Only the supported payment statuses are allowed.
        CheckConstraint(
            "status IN ('APPROVED', 'DECLINED')",
            name="ck_payments_status",
        ),
    )

    # Unique payment identifier.
    id = Column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid4()),
    )

    # Associated order identifier.
    order_id = Column(
        String(36),
        nullable=False,
    )

    # Prevent duplicate payment requests.
    idempotency_key = Column(
        String(120),
        nullable=False,
    )

    # Payment amount.
    amount = Column(
        Numeric(12, 2),
        nullable=False,
    )

    # Currency defaults to INR.
    currency = Column(
        CHAR(3),
        nullable=False,
        default="INR",
    )

    # Payment result.
    status = Column(
        String(20),
        nullable=False,
    )

    # Mock payment reference.
    provider_reference = Column(
        String(120),
        nullable=True,
    )

    # Payment creation timestamp.
    created_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )
