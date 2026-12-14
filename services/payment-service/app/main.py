from datetime import datetime
from decimal import Decimal
from uuid import uuid4

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from prometheus_fastapi_instrumentator import Instrumentator
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Payment

# Initialize FastAPI application.
app = FastAPI(
    title="RetailOps Payment Service",
    description="Simulates payment authorization for RetailOps orders.",
    version="1.0.0",
)

# Expose Prometheus metrics at /metrics.
Instrumentator().instrument(app).expose(app, include_in_schema=False)


# Payment creation request schema.
class PaymentCreate(BaseModel):
    order_id: str = Field(
        min_length=36,
        max_length=36,
    )

    amount: Decimal = Field(
        gt=0,
        max_digits=12,
        decimal_places=2,
    )

    currency: str = Field(
        default="INR",
        pattern=r"^[A-Z]{3}$",
    )

    # Mock token only. Never send real card details.
    payment_method_token: str = Field(
        min_length=1,
        max_length=120,
    )


# Payment response schema.
class PaymentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    order_id: str
    idempotency_key: str
    amount: Decimal
    currency: str
    status: str
    provider_reference: str | None
    created_at: datetime


# Convert a database payment to an API response.
def build_payment_response(payment: Payment) -> PaymentResponse:
    return PaymentResponse.model_validate(payment)


# Return the appropriate response for an existing payment.
def payment_result(payment: Payment) -> JSONResponse:

    response_data = jsonable_encoder(build_payment_response(payment))

    if payment.status == "DECLINED":
        return JSONResponse(
            status_code=402,
            content=response_data,
        )

    return JSONResponse(
        status_code=201,
        content=response_data,
    )


# Home endpoint.
@app.get("/")
def home():
    return {
        "service": "RetailOps Payment Service",
        "status": "running",
        "version": "1.0.0",
    }


# Application liveness check.
@app.get("/health/live")
def health_live():
    return {
        "status": "alive",
        "service": "payment-service",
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
            detail="Payment database is unavailable",
        ) from exc


# Simulate payment authorization.
@app.post(
    "/api/v1/payments",
    response_model=PaymentResponse,
    status_code=201,
)
def create_payment(
    request: PaymentCreate,
    idempotency_key: str = Header(
        ...,
        alias="Idempotency-Key",
        min_length=8,
        max_length=120,
    ),
    db: Session = Depends(get_db),
):

    # Step 1: Check whether this request was already processed.
    existing_payment = db.scalar(
        select(Payment).where(Payment.idempotency_key == idempotency_key)
    )

    if existing_payment:
        # Do not allow the same key to be reused
        # for a different payment request.
        if (
            existing_payment.order_id != request.order_id
            or existing_payment.amount != request.amount
            or existing_payment.currency != request.currency
        ):
            raise HTTPException(
                status_code=409,
                detail="Idempotency key was already used for a different request",
            )

        return payment_result(existing_payment)

    # Step 2: Prevent a second payment for the same order.
    existing_order_payment = db.scalar(
        select(Payment).where(Payment.order_id == request.order_id)
    )

    if existing_order_payment:
        raise HTTPException(
            status_code=409,
            detail="A payment already exists for this order. Reuse its Idempotency-Key.",
        )

    # Step 3: Simulate the payment provider.
    if request.payment_method_token == "tok_declined":
        payment_status = "DECLINED"
    else:
        payment_status = "APPROVED"

    # Step 4: Create payment record.
    payment = Payment(
        order_id=request.order_id,
        idempotency_key=idempotency_key,
        amount=request.amount,
        currency=request.currency,
        status=payment_status,
        provider_reference=f"MOCK-{uuid4().hex}",
    )

    try:
        db.add(payment)
        db.commit()
        db.refresh(payment)

    except IntegrityError as exc:
        db.rollback()

        # Handle a concurrent request using the same key.
        existing_payment = db.scalar(
            select(Payment).where(Payment.idempotency_key == idempotency_key)
        )

        if existing_payment is not None and (
            existing_payment.order_id == request.order_id
            and existing_payment.amount == request.amount
            and existing_payment.currency == request.currency
        ):
            return payment_result(existing_payment)

        raise HTTPException(
            status_code=409,
            detail="Conflicting payment request",
        ) from exc

    except SQLAlchemyError as exc:
        db.rollback()

        raise HTTPException(
            status_code=503,
            detail="Payment database operation failed",
        ) from exc

    # Step 5: Return approved or declined result.
    return payment_result(payment)


# Retrieve a payment by ID.
@app.get(
    "/api/v1/payments/{payment_id}",
    response_model=PaymentResponse,
)
def get_payment(
    payment_id: str,
    db: Session = Depends(get_db),
):

    payment = db.scalar(select(Payment).where(Payment.id == payment_id))

    if payment is None:
        raise HTTPException(
            status_code=404,
            detail="Payment not found",
        )

    return payment
