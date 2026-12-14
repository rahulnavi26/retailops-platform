import asyncio
from contextlib import asynccontextmanager
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import uuid4

from fastapi import (
    Depends,
    FastAPI,
    Header,
    HTTPException,
    Response,
)
from prometheus_fastapi_instrumentator import Instrumentator
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.clients import (
    DownstreamConflict,
    DownstreamResourceNotFound,
    DownstreamServiceError,
    authorize_payment,
    confirm_reservation,
    get_customer,
    get_product,
    release_reservation,
    reserve_stock,
)
from app.database import get_db
from app.models import Order, OutboxEvent
from app.outbox_publisher import run_publisher
from app.schemas import OrderCreateRequest

# Initialize FastAPI application.


@asynccontextmanager
async def lifespan(app: FastAPI):
    publisher_task = asyncio.create_task(
        run_publisher(),
        name="order-outbox-publisher",
    )
    app.state.outbox_publisher_task = publisher_task

    try:
        yield
    finally:
        publisher_task.cancel()
        await asyncio.gather(publisher_task, return_exceptions=True)


app = FastAPI(
    lifespan=lifespan,
    title="RetailOps Order Service",
    description="Manages customer orders and order processing.",
    version="1.0.0",
)

# Expose Prometheus metrics at /metrics.
Instrumentator().instrument(app).expose(app, include_in_schema=False)


# Response schema for an order.
class OrderResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    idempotency_key: str
    customer_id: str
    customer_email: str
    items: list[dict[str, Any]]
    total_amount: Decimal
    currency: str
    status: str
    payment_id: str | None
    created_at: datetime


# Save a changed order state.
def update_order_state(
    db: Session,
    order: Order,
    new_status: str,
    payment_id: str | None = None,
):
    order.status = new_status

    if payment_id:
        order.payment_id = payment_id

    try:
        db.commit()
        db.refresh(order)

    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=503,
            detail="Unable to save order state; reconciliation required",
        ) from exc


# Home endpoint.
@app.get("/")
def home():
    return {
        "service": "RetailOps Order Service",
        "status": "running",
        "version": "1.0.0",
    }


# Application liveness check.
@app.get("/health/live")
def health_live():
    return {
        "status": "alive",
        "service": "order-service",
    }


# Database readiness check.
@app.get("/health/ready")
def health_ready(db: Session = Depends(get_db)):
    try:
        db.execute(text("SELECT 1"))

        return {
            "status": "ready",
            "database": "connected",
        }

    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=503,
            detail="Order database is unavailable",
        ) from exc


# Get all orders.
@app.get(
    "/api/v1/orders",
    response_model=list[OrderResponse],
)
def get_orders(db: Session = Depends(get_db)):
    statement = select(Order).order_by(Order.created_at.desc())

    return db.scalars(statement).all()


# Get an order by ID.
@app.get(
    "/api/v1/orders/{order_id}",
    response_model=OrderResponse,
)
def get_order(
    order_id: str,
    db: Session = Depends(get_db),
):
    order = db.scalar(select(Order).where(Order.id == order_id))

    if order is None:
        raise HTTPException(
            status_code=404,
            detail="Order not found",
        )

    return order


# Create and process an order.
@app.post(
    "/api/v1/orders",
    response_model=OrderResponse,
    status_code=201,
)
def create_order(
    request: OrderCreateRequest,
    response: Response,
    idempotency_key: str = Header(
        ...,
        alias="Idempotency-Key",
        min_length=8,
        max_length=100,
    ),
    db: Session = Depends(get_db),
):

    # STEP 1: Check for an existing order.
    existing_order = db.scalar(
        select(Order).where(Order.idempotency_key == idempotency_key)
    )

    if existing_order:
        response.status_code = 200
        return existing_order

    # STEP 2: Validate customer through Customer Service.
    try:
        customer = get_customer(request.customer_id)

    except DownstreamResourceNotFound as exc:
        raise HTTPException(
            status_code=404,
            detail=str(exc),
        ) from exc

    except DownstreamServiceError as exc:
        raise HTTPException(
            status_code=503,
            detail=str(exc),
        ) from exc

    customer_email = customer["email"]

    # STEP 3: Retrieve products and calculate total.
    order_items = []
    total_amount = Decimal("0.00")

    for item in request.items:
        try:
            product = get_product(item.product_id)

        except DownstreamResourceNotFound as exc:
            raise HTTPException(
                status_code=404,
                detail=str(exc),
            ) from exc

        except DownstreamServiceError as exc:
            raise HTTPException(
                status_code=503,
                detail=str(exc),
            ) from exc

        try:
            unit_price = Decimal(str(product["price"]))

            if not unit_price.is_finite() or unit_price <= 0:
                raise ValueError("Invalid product price")

        except (InvalidOperation, TypeError, ValueError) as exc:
            raise HTTPException(
                status_code=503,
                detail="Product Service returned an invalid price",
            ) from exc

        quantity = item.quantity
        line_total = (unit_price * quantity).quantize(Decimal("0.01"))

        total_amount += line_total

        # Save a historical product and price snapshot.
        order_items.append(
            {
                "product_id": item.product_id,
                "sku": product["sku"],
                "name": product["name"],
                "quantity": quantity,
                "unit_price": str(unit_price),
                "line_total": str(line_total),
            }
        )

    total_amount = total_amount.quantize(Decimal("0.01"))

    # STEP 4: Create and persist the PROCESSING order.
    order_id = str(uuid4())

    order = Order(
        id=order_id,
        idempotency_key=idempotency_key,
        customer_id=request.customer_id,
        customer_email=customer_email,
        items=order_items,
        total_amount=total_amount,
        currency="INR",
        status="PROCESSING",
    )

    try:
        db.add(order)
        db.commit()
        db.refresh(order)

    except IntegrityError as exc:
        db.rollback()

        # Handle concurrent requests with the same idempotency key.
        existing_order = db.scalar(
            select(Order).where(Order.idempotency_key == idempotency_key)
        )

        if existing_order:
            response.status_code = 200
            return existing_order

        raise HTTPException(
            status_code=409,
            detail="Conflicting order creation request",
        ) from exc

    except SQLAlchemyError as exc:
        db.rollback()

        raise HTTPException(
            status_code=503,
            detail="Unable to create order",
        ) from exc

    # STEP 5: Reserve inventory through Product Service.
    reservation_items = [
        {
            "product_id": item["product_id"],
            "quantity": item["quantity"],
        }
        for item in order_items
    ]

    try:
        reserve_stock(
            order_id=order.id,
            items=reservation_items,
        )

    except (
        DownstreamConflict,
        DownstreamResourceNotFound,
    ) as exc:
        update_order_state(
            db,
            order,
            "REJECTED",
        )

        raise HTTPException(
            status_code=409,
            detail=f"Inventory reservation failed: {exc}",
        ) from exc

    except DownstreamServiceError as exc:
        # The reservation outcome may be unknown.
        update_order_state(
            db,
            order,
            "REQUIRES_REVIEW",
        )

        raise HTTPException(
            status_code=503,
            detail="Inventory reservation outcome is unknown; reconciliation required",
        ) from exc

    # STEP 6: Authorize mock payment.
    payment_idempotency_key = f"payment-{order.id}"

    try:
        payment = authorize_payment(
            order_id=order.id,
            amount=format(total_amount, ".2f"),
            currency=order.currency,
            payment_method_token=request.payment_method_token,
            idempotency_key=payment_idempotency_key,
        )

    except (
        DownstreamServiceError,
        DownstreamConflict,
    ) as exc:
        # Never release stock when payment outcome is unknown.
        update_order_state(
            db,
            order,
            "PAYMENT_REQUIRES_REVIEW",
        )

        raise HTTPException(
            status_code=503,
            detail="Payment outcome is unknown; reconciliation required",
        ) from exc

    # STEP 7: Handle a declined payment.
    if payment["status"] == "DECLINED":
        try:
            release_reservation(order.id)

        except (
            DownstreamServiceError,
            DownstreamConflict,
            DownstreamResourceNotFound,
        ) as exc:
            update_order_state(
                db,
                order,
                "REQUIRES_REVIEW",
            )

            raise HTTPException(
                status_code=503,
                detail="Payment declined, but inventory release requires reconciliation",
            ) from exc

        # Payment was declined and inventory was released.
        update_order_state(
            db,
            order,
            "PAYMENT_FAILED",
        )

        raise HTTPException(
            status_code=402,
            detail={
                "message": "Payment declined",
                "order_id": order.id,
                "status": order.status,
            },
        )

    # STEP 8: Payment approved. Confirm inventory.
    try:
        confirm_reservation(order.id)

    except (
        DownstreamServiceError,
        DownstreamConflict,
        DownstreamResourceNotFound,
    ) as exc:
        # Payment has already been approved.
        # Do not pretend that it was automatically reversed.
        update_order_state(
            db,
            order,
            "FULFILLMENT_REQUIRES_REVIEW",
            payment_id=payment["id"],
        )

        raise HTTPException(
            status_code=503,
            detail="Payment approved but inventory confirmation failed; manual reconciliation required",
        ) from exc

    # STEP 9: Save CONFIRMED order and outbox event
    # in the SAME Order Service database transaction.
    event_id = str(uuid4())

    event = OutboxEvent(
        id=event_id,
        event_type="ORDER_CONFIRMED",
        aggregate_id=order.id,
        payload={
            "event_id": event_id,
            "event_type": "ORDER_CONFIRMED",
            "order_id": order.id,
            "customer_email": order.customer_email,
            "amount": format(total_amount, ".2f"),
            "currency": order.currency,
        },
    )

    order.status = "CONFIRMED"
    order.payment_id = payment["id"]

    try:
        db.add(event)
        db.commit()
        db.refresh(order)

    except SQLAlchemyError as exc:
        db.rollback()

        raise HTTPException(
            status_code=503,
            detail=(
                "Payment and inventory were processed, "
                "but order confirmation could not be persisted; "
                "manual reconciliation required"
            ),
        ) from exc

    return order
