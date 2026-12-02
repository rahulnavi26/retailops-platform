
from datetime import datetime

from sqlalchemy import (
    String,
    Integer,
    Numeric,
    DateTime,
    ForeignKey,
    UniqueConstraint,
    CheckConstraint,
    func,
    text,
)

from sqlalchemy.orm import Mapped, mapped_column

from .database import Base


# Product database table
class Product(Base):

    __tablename__ = "products"

    __table_args__ = (
        CheckConstraint("price > 0"),
        CheckConstraint("stock_on_hand >= 0"),
        CheckConstraint("reserved_quantity >= 0"),
        CheckConstraint("reserved_quantity <= stock_on_hand"),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
    )

    sku: Mapped[str] = mapped_column(
        String(60),
        unique=True,
        index=True,
        nullable=False,
    )

    name: Mapped[str] = mapped_column(
        String(160),
        nullable=False,
    )

    description: Mapped[str | None] = mapped_column(
        String(1000),
        nullable=True,
    )

    price: Mapped[float] = mapped_column(
        Numeric(12, 2),
        nullable=False,
    )

    stock_on_hand: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    reserved_quantity: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    @property
    def available_quantity(self):
        return self.stock_on_hand - self.reserved_quantity


# Stock reservation database table
class StockReservation(Base):

    __tablename__ = "stock_reservations"

    __table_args__ = (
        UniqueConstraint(
            "order_id",
            "product_id",
            name="uq_reservation_order_product",
        ),
        CheckConstraint("quantity > 0"),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
    )

    order_id: Mapped[str] = mapped_column(
        String(36),
        index=True,
        nullable=False,
    )

    product_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("products.id"),
        nullable=False,
    )

    quantity: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="RESERVED",
    )
