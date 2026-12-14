import pytest
from app.database import Base, get_db
from app.main import app
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool


@pytest.fixture
def client(tmp_path):
    """Create an isolated SQLite database for each test."""

    db_file = tmp_path / "test_product.db"

    engine = create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread": False},
        poolclass=NullPool,
    )

    TestingSessionLocal = sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
    )

    Base.metadata.create_all(bind=engine)

    def override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db

    with TestClient(app) as test_client:
        yield test_client

    app.dependency_overrides.clear()
    Base.metadata.drop_all(bind=engine)
    engine.dispose()


def create_product(client, sku="SKU-100", stock=10):
    """Helper function to create a product."""

    payload = {
        "sku": sku,
        "name": "Wireless Mouse",
        "description": "Ergonomic wireless mouse",
        "price": "799.00",
        "stock_on_hand": stock,
    }

    response = client.post("/api/v1/products", json=payload)

    assert response.status_code == 201

    return response.json()


def test_home_endpoint(client):
    response = client.get("/")

    assert response.status_code == 200
    assert response.json()["message"] == ("Welcome to RetailOps Product Service")


def test_health_endpoint(client):
    response = client.get("/health/live")

    assert response.status_code == 200
    assert response.json()["status"] == "alive"


def test_readiness_endpoint(client):
    response = client.get("/health/ready")

    assert response.status_code == 200
    assert response.json()["status"] == "ready"


def test_create_product(client):
    product = create_product(client)

    assert product["sku"] == "SKU-100"
    assert product["name"] == "Wireless Mouse"
    assert product["stock_on_hand"] == 10
    assert product["reserved_quantity"] == 0
    assert product["available_quantity"] == 10
    assert product["id"]


def test_duplicate_product_sku(client):
    create_product(client, sku="SKU-100")

    response = client.post(
        "/api/v1/products",
        json={
            "sku": "sku-100",
            "name": "Another Mouse",
            "price": "599.00",
            "stock_on_hand": 5,
        },
    )

    assert response.status_code == 409


def test_list_products(client):
    create_product(client, sku="SKU-100")
    create_product(client, sku="SKU-200")

    response = client.get("/api/v1/products")

    assert response.status_code == 200
    assert len(response.json()) == 2


def test_get_product_by_id(client):
    product = create_product(client)

    response = client.get(f"/api/v1/products/{product['id']}")

    assert response.status_code == 200
    assert response.json()["id"] == product["id"]


def test_get_unknown_product(client):
    response = client.get("/api/v1/products/unknown-product-id")

    assert response.status_code == 404


def test_reserve_stock(client):
    product = create_product(client, stock=10)

    response = client.post(
        "/api/v1/products/reservations",
        json={
            "order_id": "order-001",
            "items": [
                {
                    "product_id": product["id"],
                    "quantity": 3,
                }
            ],
        },
    )

    assert response.status_code == 200
    assert response.json()[0]["status"] == "RESERVED"

    updated_product = client.get(f"/api/v1/products/{product['id']}").json()

    assert updated_product["stock_on_hand"] == 10
    assert updated_product["reserved_quantity"] == 3
    assert updated_product["available_quantity"] == 7


def test_insufficient_stock(client):
    product = create_product(client, stock=2)

    response = client.post(
        "/api/v1/products/reservations",
        json={
            "order_id": "order-002",
            "items": [
                {
                    "product_id": product["id"],
                    "quantity": 5,
                }
            ],
        },
    )

    assert response.status_code == 409
    assert "Insufficient stock" in response.json()["detail"]


def test_duplicate_reservation(client):
    product = create_product(client, stock=10)

    payload = {
        "order_id": "order-003",
        "items": [
            {
                "product_id": product["id"],
                "quantity": 2,
            }
        ],
    }

    first_response = client.post(
        "/api/v1/products/reservations",
        json=payload,
    )

    second_response = client.post(
        "/api/v1/products/reservations",
        json=payload,
    )

    assert first_response.status_code == 200
    assert second_response.status_code == 409


def test_confirm_reservation(client):
    product = create_product(client, stock=10)

    client.post(
        "/api/v1/products/reservations",
        json={
            "order_id": "order-004",
            "items": [
                {
                    "product_id": product["id"],
                    "quantity": 3,
                }
            ],
        },
    )

    response = client.post("/api/v1/products/reservations/order-004/confirm")

    assert response.status_code == 200
    assert response.json()[0]["status"] == "CONFIRMED"

    updated_product = client.get(f"/api/v1/products/{product['id']}").json()

    assert updated_product["stock_on_hand"] == 7
    assert updated_product["reserved_quantity"] == 0
    assert updated_product["available_quantity"] == 7


def test_confirm_reservation_is_idempotent(client):
    product = create_product(client, stock=10)

    client.post(
        "/api/v1/products/reservations",
        json={
            "order_id": "order-005",
            "items": [
                {
                    "product_id": product["id"],
                    "quantity": 3,
                }
            ],
        },
    )

    first = client.post("/api/v1/products/reservations/order-005/confirm")

    second = client.post("/api/v1/products/reservations/order-005/confirm")

    assert first.status_code == 200
    assert second.status_code == 200

    updated_product = client.get(f"/api/v1/products/{product['id']}").json()

    assert updated_product["stock_on_hand"] == 7


def test_release_reservation(client):
    product = create_product(client, stock=10)

    client.post(
        "/api/v1/products/reservations",
        json={
            "order_id": "order-006",
            "items": [
                {
                    "product_id": product["id"],
                    "quantity": 4,
                }
            ],
        },
    )

    response = client.post("/api/v1/products/reservations/order-006/release")

    assert response.status_code == 200
    assert response.json()[0]["status"] == "RELEASED"

    updated_product = client.get(f"/api/v1/products/{product['id']}").json()

    assert updated_product["stock_on_hand"] == 10
    assert updated_product["reserved_quantity"] == 0
    assert updated_product["available_quantity"] == 10
