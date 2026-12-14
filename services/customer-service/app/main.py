from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, status
from prometheus_fastapi_instrumentator import Instrumentator
from pydantic import BaseModel, ConfigDict, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from .database import get_db
from .models import Customer as CustomerModel

# Create FastAPI application
app = FastAPI(
    title="RetailOps Customer Service",
    description="API for managing retail customers",
    version="1.0.0",
)

# Expose Prometheus metrics at /metrics.
Instrumentator().instrument(app).expose(app, include_in_schema=False)


# Customer input schema
class CustomerCreate(BaseModel):
    full_name: str = Field(min_length=1, max_length=120)
    email: EmailStr
    phone: str | None = Field(default=None, max_length=30)


# Customer response schema
class CustomerResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    full_name: str
    email: EmailStr
    phone: str | None = None


# Home endpoint
@app.get("/")
def home():
    return {"message": "Welcome to RetailOps Customer Service"}


# Application health check
@app.get("/health/live")
def health_check():
    return {"status": "alive"}


# Database readiness check
@app.get("/health/ready")
def readiness_check(db: Session = Depends(get_db)):
    try:
        db.execute(select(1))
    except SQLAlchemyError:
        raise HTTPException(
            status_code=503,
            detail="Database is unavailable",
        )

    return {
        "status": "ready",
        "database": "connected",
    }


# Create a new customer
@app.post(
    "/api/v1/customers",
    response_model=CustomerResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_customer(
    customer: CustomerCreate,
    db: Session = Depends(get_db),
):

    email = str(customer.email).strip().lower()
    full_name = customer.full_name.strip()

    if not full_name:
        raise HTTPException(
            status_code=422,
            detail="Customer name cannot be empty",
        )

    # Check whether the email already exists
    existing_customer = db.scalar(
        select(CustomerModel).where(CustomerModel.email == email)
    )

    if existing_customer:
        raise HTTPException(
            status_code=409,
            detail="Customer email already exists",
        )

    # Create a new database object
    new_customer = CustomerModel(
        id=str(uuid4()),
        full_name=full_name,
        email=email,
        phone=customer.phone,
    )

    # Save the customer to PostgreSQL
    db.add(new_customer)

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Customer email already exists",
        )

    # Get the saved database record
    db.refresh(new_customer)

    return new_customer


# Get all customers
@app.get(
    "/api/v1/customers",
    response_model=list[CustomerResponse],
)
def get_customers(db: Session = Depends(get_db)):

    statement = select(CustomerModel).order_by(CustomerModel.created_at.desc())

    customers = db.scalars(statement).all()

    return customers


# Get customer using customer ID
@app.get(
    "/api/v1/customers/{customer_id}",
    response_model=CustomerResponse,
)
def get_customer(
    customer_id: str,
    db: Session = Depends(get_db),
):

    customer = db.get(CustomerModel, customer_id)

    if customer is None:
        raise HTTPException(
            status_code=404,
            detail="Customer not found",
        )

    return customer
