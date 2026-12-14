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

    db_file = tmp_path / "test_customer.db"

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


def test_home_endpoint(client):
    response = client.get("/")

    assert response.status_code == 200
    assert response.json()["message"] == ("Welcome to RetailOps Customer Service")


def test_health_endpoint(client):
    response = client.get("/health/live")

    assert response.status_code == 200
    assert response.json()["status"] == "alive"


def test_readiness_endpoint(client):
    response = client.get("/health/ready")

    assert response.status_code == 200
    assert response.json()["status"] == "ready"


def test_create_customer(client):
    payload = {
        "full_name": "Rahul Navi",
        "email": "rahul@example.com",
        "phone": "9876543210",
    }

    response = client.post("/api/v1/customers", json=payload)

    assert response.status_code == 201

    data = response.json()

    assert data["full_name"] == "Rahul Navi"
    assert data["email"] == "rahul@example.com"
    assert data["phone"] == "9876543210"
    assert data["id"]


def test_customer_name_and_email_normalization(client):
    payload = {
        "full_name": "  Rahul Navi  ",
        "email": "RAHUL@EXAMPLE.COM",
    }

    response = client.post("/api/v1/customers", json=payload)

    assert response.status_code == 201
    assert response.json()["full_name"] == "Rahul Navi"
    assert response.json()["email"] == "rahul@example.com"


def test_duplicate_customer_email(client):
    payload = {
        "full_name": "Rahul Navi",
        "email": "rahul@example.com",
    }

    first_response = client.post(
        "/api/v1/customers",
        json=payload,
    )

    second_response = client.post(
        "/api/v1/customers",
        json=payload,
    )

    assert first_response.status_code == 201
    assert second_response.status_code == 409


def test_get_customer_by_id(client):
    payload = {
        "full_name": "Rahul Navi",
        "email": "rahul@example.com",
    }

    create_response = client.post(
        "/api/v1/customers",
        json=payload,
    )

    customer_id = create_response.json()["id"]

    response = client.get(f"/api/v1/customers/{customer_id}")

    assert response.status_code == 200
    assert response.json()["id"] == customer_id


def test_get_unknown_customer(client):
    response = client.get("/api/v1/customers/unknown-customer-id")

    assert response.status_code == 404


def test_list_customers(client):
    payload = {
        "full_name": "Rahul Navi",
        "email": "rahul@example.com",
    }

    client.post("/api/v1/customers", json=payload)

    response = client.get("/api/v1/customers")

    assert response.status_code == 200
    assert len(response.json()) == 1
    assert response.json()[0]["email"] == "rahul@example.com"
