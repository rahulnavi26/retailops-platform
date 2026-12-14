from datetime import datetime
from decimal import Decimal
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, status
from prometheus_fastapi_instrumentator import Instrumentator
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from .database import get_db
from .models import Product as ProductModel
from .models import StockReservation as StockReservationModel

# =========================================================
# 1. FASTAPI APPLICATION
# =========================================================

app = FastAPI(
    title="RetailOps Product Service",
    description="API for managing products and inventory",
    version="1.0.0",
)

# Expose Prometheus metrics at /metrics.
Instrumentator().instrument(app).expose(app, include_in_schema=False)


# =========================================================
# 2. PYDANTIC SCHEMAS
# =========================================================


# Request schema for creating a product
class ProductCreate(BaseModel):
    sku: str = Field(min_length=1, max_length=60)
    name: str = Field(min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=1000)
    price: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    stock_on_hand: int = Field(ge=0)


# Response schema for product information
class ProductResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    sku: str
    name: str
    description: str | None
    price: Decimal
    stock_on_hand: int
    reserved_quantity: int
    available_quantity: int
    created_at: datetime


# One product inside a reservation request
class ReservationItem(BaseModel):
    product_id: str = Field(min_length=1, max_length=36)
    quantity: int = Field(gt=0)


# Complete reservation request
class ReserveStockRequest(BaseModel):
    order_id: str = Field(min_length=1, max_length=36)
    items: list[ReservationItem] = Field(min_length=1)


# Reservation response
class ReservationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    order_id: str
    product_id: str
    quantity: int
    status: str


# =========================================================
# 3. HOME AND HEALTH ENDPOINTS
# =========================================================


@app.get("/")
def home():
    return {"message": "Welcome to RetailOps Product Service"}


@app.get("/health/live")
def health_check():
    return {"status": "alive"}


@app.get("/health/ready")
def readiness_check(db: Session = Depends(get_db)):

    try:
        db.execute(select(1))

    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(
            status_code=503,
            detail="Database is unavailable",
        )

    return {
        "status": "ready",
        "database": "connected",
    }


# =========================================================
# 4. PRODUCT CREATION API
# =========================================================


@app.post(
    "/api/v1/products",
    response_model=ProductResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_product(
    product: ProductCreate,
    db: Session = Depends(get_db),
):

    sku = product.sku.strip().upper()
    name = product.name.strip()

    if not sku or not name:
        raise HTTPException(
            status_code=422,
            detail="SKU and product name cannot be empty",
        )

    # Check whether SKU already exists
    existing_product = db.scalar(select(ProductModel).where(ProductModel.sku == sku))

    if existing_product:
        raise HTTPException(
            status_code=409,
            detail="Product SKU already exists",
        )

    # Create product object
    new_product = ProductModel(
        id=str(uuid4()),
        sku=sku,
        name=name,
        description=product.description,
        price=product.price,
        stock_on_hand=product.stock_on_hand,
        reserved_quantity=0,
    )

    db.add(new_product)

    try:
        db.commit()
        db.refresh(new_product)

    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Product SKU already exists",
        )

    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(
            status_code=503,
            detail="Database operation failed",
        )

    return new_product


# =========================================================
# 5. GET ALL PRODUCTS API
# =========================================================


@app.get(
    "/api/v1/products",
    response_model=list[ProductResponse],
)
def get_products(db: Session = Depends(get_db)):

    statement = select(ProductModel).order_by(ProductModel.created_at.desc())

    products = db.scalars(statement).all()

    return products


# =========================================================
# 6. GET PRODUCT BY ID API
# =========================================================


@app.get(
    "/api/v1/products/{product_id}",
    response_model=ProductResponse,
)
def get_product(
    product_id: str,
    db: Session = Depends(get_db),
):

    product = db.get(ProductModel, product_id)

    if product is None:
        raise HTTPException(
            status_code=404,
            detail="Product not found",
        )

    return product


# =========================================================
# 7. RESERVE STOCK API
# =========================================================


@app.post(
    "/api/v1/products/reservations",
    response_model=list[ReservationResponse],
    status_code=status.HTTP_200_OK,
)
def reserve_stock(
    request: ReserveStockRequest,
    db: Session = Depends(get_db),
):

    order_id = request.order_id.strip()

    if not order_id:
        raise HTTPException(
            status_code=422,
            detail="Order ID cannot be empty",
        )

    # Prevent duplicate product IDs in one request
    product_ids = [item.product_id for item in request.items]

    if len(product_ids) != len(set(product_ids)):
        raise HTTPException(
            status_code=422,
            detail="Duplicate product IDs are not allowed",
        )

    reservations = []

    try:
        # Lock products in a consistent order
        for item in sorted(
            request.items,
            key=lambda x: x.product_id,
        ):
            # Retrieve and lock product row
            product = db.scalar(
                select(ProductModel)
                .where(ProductModel.id == item.product_id)
                .with_for_update()
            )

            if product is None:
                raise HTTPException(
                    status_code=404,
                    detail=f"Product {item.product_id} not found",
                )

            # Check whether reservation already exists
            existing = db.scalar(
                select(StockReservationModel).where(
                    StockReservationModel.order_id == order_id,
                    StockReservationModel.product_id == item.product_id,
                )
            )

            if existing:
                raise HTTPException(
                    status_code=409,
                    detail="Reservation already exists for this order",
                )

            # Calculate available stock
            available = product.stock_on_hand - product.reserved_quantity

            # Validate stock availability
            if available < item.quantity:
                raise HTTPException(
                    status_code=409,
                    detail=f"Insufficient stock. Available: {available}",
                )

            # Increase reserved quantity
            product.reserved_quantity += item.quantity

            # Create reservation record
            new_reservation = StockReservationModel(
                id=str(uuid4()),
                order_id=order_id,
                product_id=item.product_id,
                quantity=item.quantity,
                status="RESERVED",
            )

            db.add(new_reservation)
            reservations.append(new_reservation)

        # Save product and reservation changes together
        db.commit()

        for reservation in reservations:
            db.refresh(reservation)

        return reservations

    except HTTPException:
        db.rollback()
        raise

    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Conflicting reservation already exists",
        )

    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(
            status_code=503,
            detail="Database operation failed",
        )


# =========================================================
# 8. CONFIRM RESERVATION API
# =========================================================


@app.post(
    "/api/v1/products/reservations/{order_id}/confirm",
    response_model=list[ReservationResponse],
)
def confirm_reservation(
    order_id: str,
    db: Session = Depends(get_db),
):

    order_id = order_id.strip()

    if not order_id:
        raise HTTPException(
            status_code=422,
            detail="Order ID cannot be empty",
        )

    # Retrieve and lock reservations for this order
    reservations = db.scalars(
        select(StockReservationModel)
        .where(StockReservationModel.order_id == order_id)
        .order_by(StockReservationModel.product_id)
        .with_for_update()
    ).all()

    if not reservations:
        raise HTTPException(
            status_code=404,
            detail="No reservations found for this order",
        )

    try:
        for reservation in reservations:
            # Prevent repeated stock deduction
            if reservation.status == "CONFIRMED":
                continue

            if reservation.status != "RESERVED":
                raise HTTPException(
                    status_code=409,
                    detail="Reservation cannot be confirmed",
                )

            # Retrieve and lock product
            product = db.scalar(
                select(ProductModel)
                .where(ProductModel.id == reservation.product_id)
                .with_for_update()
            )

            if product is None:
                raise HTTPException(
                    status_code=409,
                    detail="Reserved product no longer exists",
                )

            if (
                product.stock_on_hand < reservation.quantity
                or product.reserved_quantity < reservation.quantity
            ):
                raise HTTPException(
                    status_code=409,
                    detail="Inventory quantities are inconsistent",
                )

            # Deduct confirmed quantity from physical stock
            product.stock_on_hand -= reservation.quantity

            # Remove quantity from reserved stock
            product.reserved_quantity -= reservation.quantity

            # Update reservation status
            reservation.status = "CONFIRMED"

        db.commit()

        for reservation in reservations:
            db.refresh(reservation)

        return reservations

    except HTTPException:
        db.rollback()
        raise

    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(
            status_code=503,
            detail="Database operation failed",
        )


# =========================================================
# 9. RELEASE RESERVATION API
# =========================================================


@app.post(
    "/api/v1/products/reservations/{order_id}/release",
    response_model=list[ReservationResponse],
)
def release_reservation(
    order_id: str,
    db: Session = Depends(get_db),
):

    order_id = order_id.strip()

    if not order_id:
        raise HTTPException(
            status_code=422,
            detail="Order ID cannot be empty",
        )

    # Retrieve and lock reservations
    reservations = db.scalars(
        select(StockReservationModel)
        .where(StockReservationModel.order_id == order_id)
        .order_by(StockReservationModel.product_id)
        .with_for_update()
    ).all()

    if not reservations:
        raise HTTPException(
            status_code=404,
            detail="No reservations found for this order",
        )

    try:
        for reservation in reservations:
            # Prevent repeated stock release
            if reservation.status == "RELEASED":
                continue

            if reservation.status != "RESERVED":
                raise HTTPException(
                    status_code=409,
                    detail="Reservation cannot be released",
                )

            # Retrieve and lock product
            product = db.scalar(
                select(ProductModel)
                .where(ProductModel.id == reservation.product_id)
                .with_for_update()
            )

            if product is None:
                raise HTTPException(
                    status_code=409,
                    detail="Reserved product no longer exists",
                )

            if product.reserved_quantity < reservation.quantity:
                raise HTTPException(
                    status_code=409,
                    detail="Reserved quantity is inconsistent",
                )

            # Return reserved quantity to available stock
            product.reserved_quantity -= reservation.quantity

            # Update reservation status
            reservation.status = "RELEASED"

        db.commit()

        for reservation in reservations:
            db.refresh(reservation)

        return reservations

    except HTTPException:
        db.rollback()
        raise

    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(
            status_code=503,
            detail="Database operation failed",
        )
