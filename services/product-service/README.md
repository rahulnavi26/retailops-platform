# Product Service

The Product Service manages product information and inventory reservations in the RetailOps Platform.

## Technologies

- Python
- FastAPI
- PostgreSQL
- SQLAlchemy
- Psycopg

## Features

- Create products
- Retrieve all products
- Retrieve a product by ID
- Reserve inventory for an order
- Confirm inventory reservations
- Release inventory reservations
- Application and database health checks

## Project Structure

product-service/
- app/
  - __init__.py
  - database.py
  - main.py
  - models.py
- tests/
- .env.example
- README.md
- requirements.txt

## Configuration

Configure the PostgreSQL connection in the local `.env` file.

Use `.env.example` as a reference. Never commit your actual `.env` file or database credentials.

The local PostgreSQL database must be accessible on port 5434.

## Install Dependencies

From the RetailOps repository root:

    source .venv/bin/activate
    pip install -r services/product-service/requirements.txt

## Run Product Service

    cd services/product-service
    uvicorn app.main:app --reload --host 127.0.0.1 --port 8002

## API Documentation

Open:

http://127.0.0.1:8002/docs

## Health Endpoints

- GET /health/live
- GET /health/ready

## Product APIs

- POST /api/v1/products
- GET /api/v1/products
- GET /api/v1/products/{product_id}

## Inventory Reservation APIs

- POST /api/v1/products/reservations
- POST /api/v1/products/reservations/{order_id}/confirm
- POST /api/v1/products/reservations/{order_id}/release

## Inventory Lifecycle

1. Reserve stock for an order.
2. Confirm the reservation when the order proceeds.
3. Release the reservation if the order is cancelled before confirmation.
