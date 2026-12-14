from decimal import Decimal

import pytest
from app import main as order_main
from app.database import Base
from app.models import Order, OutboxEvent
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

CUSTOMER_ID = "11111111-1111-4111-8111-111111111111"
PRODUCT_ID = "22222222-2222-4222-8222-222222222222"
PAYMENT_ID = "33333333-3333-4333-8333-333333333333"


def valid_order_payload():
    return {
        "customer_id": CUSTOMER_ID,
        "items": [
            {
                "product_id": PRODUCT_ID,
                "quantity": 2,
            }
        ],
        "payment_method_token": "tok_test_approved",
    }


def submit_order(client, key="order-key-0001", payload=None):
    return client.post(
        "/api/v1/orders",
        json=payload or valid_order_payload(),
        headers={"Idempotency-Key": key},
    )


@pytest.fixture
def db_session(tmp_path):
    database_file = tmp_path / "order_test.db"

    engine = create_engine(
        f"sqlite:///{database_file}",
        connect_args={"check_same_thread": False},
    )

    Base.metadata.create_all(bind=engine)

    TestingSessionLocal = sessionmaker(
        bind=engine,
        autocommit=False,
        autoflush=False,
    )

    session = TestingSessionLocal()

    yield session

    session.close()
    engine.dispose()


@pytest.fixture
def client(db_session):
    def override_get_db():
        yield db_session

    order_main.app.dependency_overrides[order_main.get_db] = override_get_db

    # Do not enter the TestClient context manager:
    # that would start the background outbox publisher.
    test_client = TestClient(order_main.app)

    yield test_client

    test_client.close()
    order_main.app.dependency_overrides.clear()


@pytest.fixture(autouse=True)
def downstream_mocks(monkeypatch):
    calls = {
        "get_customer": [],
        "get_product": [],
        "reserve_stock": [],
        "authorize_payment": [],
        "confirm_reservation": [],
        "release_reservation": [],
    }

    def mock_get_customer(customer_id):
        calls["get_customer"].append(customer_id)

        return {
            "id": customer_id,
            "email": "customer@example.com",
        }

    def mock_get_product(product_id):
        calls["get_product"].append(product_id)

        return {
            "id": product_id,
            "sku": "SKU-100",
            "name": "Wireless Mouse",
            "price": "799.00",
            "available_quantity": 18,
        }

    def mock_reserve_stock(order_id, items):
        calls["reserve_stock"].append(
            {
                "order_id": order_id,
                "items": items,
            }
        )
        return []

    def mock_authorize_payment(**kwargs):
        calls["authorize_payment"].append(kwargs)

        return {
            "id": PAYMENT_ID,
            "status": "APPROVED",
        }

    def mock_confirm_reservation(order_id):
        calls["confirm_reservation"].append(order_id)
        return []

    def mock_release_reservation(order_id):
        calls["release_reservation"].append(order_id)
        return []

    monkeypatch.setattr(order_main, "get_customer", mock_get_customer)
    monkeypatch.setattr(order_main, "get_product", mock_get_product)
    monkeypatch.setattr(order_main, "reserve_stock", mock_reserve_stock)
    monkeypatch.setattr(order_main, "authorize_payment", mock_authorize_payment)
    monkeypatch.setattr(order_main, "confirm_reservation", mock_confirm_reservation)
    monkeypatch.setattr(order_main, "release_reservation", mock_release_reservation)

    return calls


def test_home_endpoint(client):
    response = client.get("/")

    assert response.status_code == 200
    assert response.json()["service"] == "RetailOps Order Service"


def test_health_endpoint(client):
    response = client.get("/health/live")

    assert response.status_code == 200
    assert response.json()["status"] == "alive"


def test_readiness_endpoint(client):
    response = client.get("/health/ready")

    assert response.status_code == 200
    assert response.json()["status"] == "ready"


def test_list_orders(client, db_session):
    create_response = submit_order(client)

    assert create_response.status_code == 201

    response = client.get("/api/v1/orders")

    assert response.status_code == 200
    assert len(response.json()) == 1


def test_get_order_by_id(client):
    create_response = submit_order(client)

    assert create_response.status_code == 201

    order_id = create_response.json()["id"]

    response = client.get(f"/api/v1/orders/{order_id}")

    assert response.status_code == 200
    assert response.json()["id"] == order_id


def test_get_unknown_order(client):
    response = client.get("/api/v1/orders/44444444-4444-4444-8444-444444444444")

    assert response.status_code == 404
    assert response.json()["detail"] == "Order not found"


def test_create_order_success(
    client,
    db_session,
    downstream_mocks,
):
    response = submit_order(client)

    assert response.status_code == 201

    data = response.json()

    assert data["customer_id"] == CUSTOMER_ID
    assert data["customer_email"] == "customer@example.com"
    assert data["status"] == "CONFIRMED"
    assert data["payment_id"] == PAYMENT_ID
    assert Decimal(str(data["total_amount"])) == Decimal("1598.00")
    assert data["currency"] == "INR"

    assert len(data["items"]) == 1
    assert data["items"][0]["sku"] == "SKU-100"
    assert data["items"][0]["name"] == "Wireless Mouse"
    assert data["items"][0]["quantity"] == 2

    order = db_session.query(Order).one()

    assert order.status == "CONFIRMED"
    assert order.payment_id == PAYMENT_ID

    events = db_session.query(OutboxEvent).all()

    assert len(events) == 1

    event = events[0]

    assert event.event_type == "ORDER_CONFIRMED"
    assert event.aggregate_id == order.id
    assert event.payload["order_id"] == order.id
    assert event.payload["customer_email"] == "customer@example.com"
    assert event.payload["amount"] == "1598.00"
    assert event.published_at is None

    assert len(downstream_mocks["get_customer"]) == 1
    assert len(downstream_mocks["get_product"]) == 1
    assert len(downstream_mocks["reserve_stock"]) == 1
    assert len(downstream_mocks["authorize_payment"]) == 1
    assert len(downstream_mocks["confirm_reservation"]) == 1


def test_order_idempotency(
    client,
    downstream_mocks,
):
    first_response = submit_order(
        client,
        key="order-idem-0001",
    )

    second_response = submit_order(
        client,
        key="order-idem-0001",
    )

    assert first_response.status_code == 201
    assert second_response.status_code == 200

    assert first_response.json()["id"] == second_response.json()["id"]

    assert len(downstream_mocks["get_customer"]) == 1
    assert len(downstream_mocks["reserve_stock"]) == 1
    assert len(downstream_mocks["authorize_payment"]) == 1


def test_duplicate_products_in_order_are_rejected(client):
    payload = valid_order_payload()

    payload["items"] = [
        {"product_id": PRODUCT_ID, "quantity": 1},
        {"product_id": PRODUCT_ID, "quantity": 2},
    ]

    response = submit_order(client, payload=payload)

    assert response.status_code == 422


def test_missing_customer_returns_404(
    client,
    db_session,
    monkeypatch,
):
    def missing_customer(customer_id):
        raise order_main.DownstreamResourceNotFound("Customer was not found")

    monkeypatch.setattr(order_main, "get_customer", missing_customer)

    response = submit_order(client)

    assert response.status_code == 404
    assert db_session.query(Order).count() == 0


def test_customer_service_error_returns_503(client, monkeypatch):
    def customer_service_error(customer_id):
        raise order_main.DownstreamServiceError("Customer Service is unavailable")

    monkeypatch.setattr(order_main, "get_customer", customer_service_error)

    response = submit_order(client)

    assert response.status_code == 503


def test_missing_product_returns_404(
    client,
    monkeypatch,
):
    def missing_product(product_id):
        raise order_main.DownstreamResourceNotFound("Product was not found")

    monkeypatch.setattr(order_main, "get_product", missing_product)

    response = submit_order(client)

    assert response.status_code == 404


def test_invalid_product_price_returns_503(client, monkeypatch):
    def invalid_product_price(product_id):
        return {
            "id": product_id,
            "sku": "SKU-100",
            "name": "Wireless Mouse",
            "price": "invalid-price",
            "available_quantity": 18,
        }

    monkeypatch.setattr(order_main, "get_product", invalid_product_price)

    response = submit_order(client)

    assert response.status_code == 503
    assert response.json()["detail"] == "Product Service returned an invalid price"


def test_inventory_conflict_rejects_order(
    client,
    db_session,
    monkeypatch,
):
    def inventory_conflict(order_id, items):
        raise order_main.DownstreamConflict("Insufficient stock")

    monkeypatch.setattr(order_main, "reserve_stock", inventory_conflict)

    response = submit_order(client)

    assert response.status_code == 409

    order = db_session.query(Order).one()

    assert order.status == "REJECTED"


def test_inventory_service_error_requires_review(
    client,
    db_session,
    monkeypatch,
):
    def inventory_error(order_id, items):
        raise order_main.DownstreamServiceError("Inventory outcome is unknown")

    monkeypatch.setattr(order_main, "reserve_stock", inventory_error)

    response = submit_order(client)

    assert response.status_code == 503

    order = db_session.query(Order).one()

    assert order.status == "REQUIRES_REVIEW"


def test_declined_payment_releases_inventory(
    client,
    db_session,
    downstream_mocks,
    monkeypatch,
):
    def declined_payment(**kwargs):
        return {
            "id": PAYMENT_ID,
            "status": "DECLINED",
        }

    monkeypatch.setattr(order_main, "authorize_payment", declined_payment)

    response = submit_order(client)

    assert response.status_code == 402
    assert response.json()["detail"]["status"] == "PAYMENT_FAILED"

    order = db_session.query(Order).one()

    assert order.status == "PAYMENT_FAILED"

    assert len(downstream_mocks["release_reservation"]) == 1


def test_uncertain_payment_requires_review(
    client,
    db_session,
    downstream_mocks,
    monkeypatch,
):
    def payment_error(**kwargs):
        raise order_main.DownstreamServiceError("Payment outcome is unknown")

    monkeypatch.setattr(order_main, "authorize_payment", payment_error)

    response = submit_order(client)

    assert response.status_code == 503

    order = db_session.query(Order).one()

    assert order.status == "PAYMENT_REQUIRES_REVIEW"

    # Do not release inventory when payment outcome is unknown.
    assert downstream_mocks["release_reservation"] == []


def test_inventory_confirmation_failure_requires_review(
    client,
    db_session,
    monkeypatch,
):
    def confirmation_error(order_id):
        raise order_main.DownstreamServiceError("Inventory confirmation failed")

    monkeypatch.setattr(
        order_main,
        "confirm_reservation",
        confirmation_error,
    )

    response = submit_order(client)

    assert response.status_code == 503

    order = db_session.query(Order).one()

    assert order.status == "FULFILLMENT_REQUIRES_REVIEW"
    assert order.payment_id == PAYMENT_ID


def test_missing_idempotency_header_returns_422(client):
    response = client.post(
        "/api/v1/orders",
        json=valid_order_payload(),
    )

    assert response.status_code == 422


def test_short_idempotency_header_returns_422(client):
    response = client.post(
        "/api/v1/orders",
        json=valid_order_payload(),
        headers={"Idempotency-Key": "short"},
    )

    assert response.status_code == 422


def test_zero_quantity_returns_422(client):
    payload = valid_order_payload()
    payload["items"][0]["quantity"] = 0

    response = submit_order(client, payload=payload)

    assert response.status_code == 422


def test_empty_order_items_returns_422(client):
    payload = valid_order_payload()
    payload["items"] = []

    response = submit_order(client, payload=payload)

    assert response.status_code == 422
