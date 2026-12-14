from decimal import Decimal

import pytest
from app import main as payment_main
from app.database import Base
from app.models import Payment
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

ORDER_ID = "11111111-1111-4111-8111-111111111111"
ANOTHER_ORDER_ID = "22222222-2222-4222-8222-222222222222"


def valid_payment_payload():
    return {
        "order_id": ORDER_ID,
        "amount": "1250.50",
        "currency": "INR",
        "payment_method_token": "tok_test_approved",
    }


def submit_payment(client, key="payment-key-0001", payload=None):
    return client.post(
        "/api/v1/payments",
        json=payload or valid_payment_payload(),
        headers={"Idempotency-Key": key},
    )


@pytest.fixture
def db_session(tmp_path):
    database_file = tmp_path / "payment_test.db"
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

    payment_main.app.dependency_overrides[payment_main.get_db] = override_get_db

    test_client = TestClient(payment_main.app)
    yield test_client

    test_client.close()
    payment_main.app.dependency_overrides.clear()


def test_home_endpoint(client):
    response = client.get("/")
    assert response.status_code == 200
    assert response.json()["service"] == "RetailOps Payment Service"


def test_health_endpoint(client):
    response = client.get("/health/live")
    assert response.status_code == 200
    assert response.json()["status"] == "alive"


def test_readiness_endpoint(client):
    response = client.get("/health/ready")
    assert response.status_code == 200
    assert response.json()["status"] == "ready"


def test_create_approved_payment(client, db_session):
    response = submit_payment(client)

    assert response.status_code == 201

    data = response.json()
    assert data["order_id"] == ORDER_ID
    assert data["status"] == "APPROVED"
    assert data["currency"] == "INR"
    assert Decimal(str(data["amount"])) == Decimal("1250.50")
    assert data["idempotency_key"] == "payment-key-0001"
    assert data["provider_reference"].startswith("MOCK-")

    payment = db_session.query(Payment).one()
    assert payment.status == "APPROVED"


def test_create_declined_payment(client, db_session):
    payload = valid_payment_payload()
    payload["payment_method_token"] = "tok_declined"

    response = submit_payment(
        client,
        key="payment-decline-001",
        payload=payload,
    )

    assert response.status_code == 402
    assert response.json()["status"] == "DECLINED"

    payment = db_session.query(Payment).one()
    assert payment.status == "DECLINED"


def test_idempotency_returns_existing_approved_payment(client, db_session):
    first = submit_payment(client, key="payment-idem-0001")
    second = submit_payment(client, key="payment-idem-0001")

    assert first.status_code == 201
    assert second.status_code == 201
    assert first.json()["id"] == second.json()["id"]
    assert db_session.query(Payment).count() == 1


def test_idempotency_returns_existing_declined_payment(client, db_session):
    payload = valid_payment_payload()
    payload["payment_method_token"] = "tok_declined"

    first = submit_payment(client, key="payment-decline-idem", payload=payload)
    second = submit_payment(client, key="payment-decline-idem", payload=payload)

    assert first.status_code == 402
    assert second.status_code == 402
    assert first.json()["id"] == second.json()["id"]
    assert db_session.query(Payment).count() == 1


def test_reusing_key_with_different_amount_returns_409(client):
    submit_payment(client, key="payment-key-amount")

    payload = valid_payment_payload()
    payload["amount"] = "2000.00"

    response = submit_payment(client, key="payment-key-amount", payload=payload)
    assert response.status_code == 409


def test_reusing_key_with_different_order_returns_409(client):
    submit_payment(client, key="payment-key-order")

    payload = valid_payment_payload()
    payload["order_id"] = ANOTHER_ORDER_ID

    response = submit_payment(client, key="payment-key-order", payload=payload)
    assert response.status_code == 409


def test_second_payment_for_same_order_returns_409(client):
    first = submit_payment(client, key="payment-first-order")
    second = submit_payment(client, key="payment-second-order")

    assert first.status_code == 201
    assert second.status_code == 409


def test_get_payment_by_id(client):
    created = submit_payment(client)
    payment_id = created.json()["id"]

    response = client.get(f"/api/v1/payments/{payment_id}")

    assert response.status_code == 200
    assert response.json()["id"] == payment_id
    assert response.json()["status"] == "APPROVED"


def test_get_unknown_payment(client):
    response = client.get("/api/v1/payments/33333333-3333-4333-8333-333333333333")

    assert response.status_code == 404
    assert response.json()["detail"] == "Payment not found"


def test_missing_idempotency_header_returns_422(client):
    response = client.post(
        "/api/v1/payments",
        json=valid_payment_payload(),
    )
    assert response.status_code == 422


def test_short_idempotency_key_returns_422(client):
    response = submit_payment(client, key="short")
    assert response.status_code == 422


def test_invalid_order_id_returns_422(client):
    payload = valid_payment_payload()
    payload["order_id"] = "invalid-order-id"

    response = submit_payment(client, payload=payload)
    assert response.status_code == 422


def test_zero_payment_amount_returns_422(client):
    payload = valid_payment_payload()
    payload["amount"] = "0"

    response = submit_payment(client, payload=payload)
    assert response.status_code == 422


def test_negative_payment_amount_returns_422(client):
    payload = valid_payment_payload()
    payload["amount"] = "-100.00"

    response = submit_payment(client, payload=payload)
    assert response.status_code == 422


def test_amount_with_too_many_decimal_places_returns_422(client):
    payload = valid_payment_payload()
    payload["amount"] = "100.123"

    response = submit_payment(client, payload=payload)
    assert response.status_code == 422


def test_amount_exceeding_maximum_digits_returns_422(client):
    payload = valid_payment_payload()
    payload["amount"] = "12345678901.00"

    response = submit_payment(client, payload=payload)
    assert response.status_code == 422


def test_invalid_currency_returns_422(client):
    payload = valid_payment_payload()
    payload["currency"] = "inr"

    response = submit_payment(client, payload=payload)
    assert response.status_code == 422


def test_empty_payment_token_returns_422(client):
    payload = valid_payment_payload()
    payload["payment_method_token"] = ""

    response = submit_payment(client, payload=payload)
    assert response.status_code == 422
