import asyncio
import json
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from app import consumer as notification_consumer
from app import main as notification_main
from app.database import Base
from app.models import Notification
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

EVENT_ID = "11111111-1111-4111-8111-111111111111"
ORDER_ID = "22222222-2222-4222-8222-222222222222"


def valid_event_payload():
    return {
        "event_id": EVENT_ID,
        "event_type": "ORDER_CONFIRMED",
        "order_id": ORDER_ID,
        "customer_email": "customer@example.com",
        "amount": "1598.00",
        "currency": "INR",
    }


class FakeMessage:
    def __init__(
        self,
        payload=None,
        message_type=None,
        message_id=None,
        raw_body=None,
    ):
        self.body = (
            raw_body if raw_body is not None else json.dumps(payload).encode("utf-8")
        )

        self.type = message_type
        self.message_id = message_id

        self.acked = False
        self.rejected = False
        self.nacked = False

        self.reject_requeue = None
        self.nack_requeue = None

    async def ack(self):
        self.acked = True

    async def reject(self, requeue=False):
        self.rejected = True
        self.reject_requeue = requeue

    async def nack(self, requeue=True):
        self.nacked = True
        self.nack_requeue = requeue


@pytest.fixture
def db_session(tmp_path):
    database_file = tmp_path / "notification_test.db"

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

    notification_main.app.dependency_overrides[notification_main.get_db] = (
        override_get_db
    )

    test_client = TestClient(notification_main.app)

    yield test_client

    test_client.close()
    notification_main.app.dependency_overrides.clear()


@pytest.fixture
def consumer_db(tmp_path, monkeypatch):
    database_file = tmp_path / "consumer_test.db"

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

    monkeypatch.setattr(
        notification_consumer,
        "SessionLocal",
        TestingSessionLocal,
    )

    yield TestingSessionLocal

    engine.dispose()


def add_notification(db, index, created_at=None):
    notification = Notification(
        id=str(uuid4()),
        event_id=str(uuid4()),
        order_id=str(uuid4()),
        recipient=f"customer{index}@example.com",
        message=f"Order {index} has been confirmed.",
        status="RECORDED",
        created_at=created_at or datetime.now(UTC),
    )

    db.add(notification)
    db.commit()
    db.refresh(notification)

    return notification


# API endpoint tests


def test_root_endpoint(client):
    response = client.get("/")

    assert response.status_code == 200
    assert response.json()["service"] == "Notification Service"
    assert response.json()["status"] == "running"


def test_health_live_endpoint(client):
    response = client.get("/health/live")

    assert response.status_code == 200
    assert response.json()["status"] == "alive"


def test_health_ready_endpoint(client):
    response = client.get("/health/ready")

    assert response.status_code == 200
    assert response.json()["status"] == "ready"


def test_list_notifications_empty(client):
    response = client.get("/api/v1/notifications")

    assert response.status_code == 200
    assert response.json() == []


def test_list_notifications(client, db_session):
    first = add_notification(db_session, 1)
    second = add_notification(db_session, 2)

    response = client.get("/api/v1/notifications")

    assert response.status_code == 200

    data = response.json()

    assert len(data) == 2
    assert {item["id"] for item in data} == {
        first.id,
        second.id,
    }


def test_notification_pagination(client, db_session):
    for index in range(1, 4):
        add_notification(
            db_session,
            index,
            datetime(2026, 1, index, tzinfo=UTC),
        )

    response = client.get("/api/v1/notifications?limit=2&offset=1")

    assert response.status_code == 200

    data = response.json()

    assert len(data) == 2
    assert data[0]["recipient"] == "customer2@example.com"
    assert data[1]["recipient"] == "customer1@example.com"


def test_notification_limit_zero_returns_422(client):
    response = client.get("/api/v1/notifications?limit=0")

    assert response.status_code == 422


def test_notification_limit_above_100_returns_422(client):
    response = client.get("/api/v1/notifications?limit=101")

    assert response.status_code == 422


def test_negative_notification_offset_returns_422(client):
    response = client.get("/api/v1/notifications?offset=-1")

    assert response.status_code == 422


def test_get_notification_by_id(client, db_session):
    notification = add_notification(db_session, 1)

    response = client.get(f"/api/v1/notifications/{notification.id}")

    assert response.status_code == 200

    data = response.json()

    assert data["id"] == notification.id
    assert data["event_id"] == notification.event_id
    assert data["recipient"] == notification.recipient
    assert data["status"] == "RECORDED"


def test_get_unknown_notification(client):
    response = client.get("/api/v1/notifications/33333333-3333-4333-8333-333333333333")

    assert response.status_code == 404
    assert response.json()["detail"] == "Notification not found"


# Event validation tests


def test_validate_event_success():
    message = FakeMessage(payload=valid_event_payload())

    event = notification_consumer.validate_event(
        valid_event_payload(),
        message,
    )

    assert event["event_id"] == EVENT_ID
    assert event["order_id"] == ORDER_ID
    assert event["recipient"] == "customer@example.com"
    assert "1598.00 INR" in event["message"]


def test_validate_event_without_amount():
    payload = {
        "event_id": EVENT_ID,
        "event_type": "ORDER_CONFIRMED",
        "order_id": ORDER_ID,
        "customer_email": "customer@example.com",
    }

    message = FakeMessage(payload=payload)

    event = notification_consumer.validate_event(
        payload,
        message,
    )

    assert event["event_id"] == EVENT_ID
    assert event["order_id"] == ORDER_ID
    assert event["message"] == (f"Your order {ORDER_ID} has been confirmed.")


def test_validate_event_non_dictionary_payload():
    message = FakeMessage(payload={})

    with pytest.raises(notification_consumer.InvalidEvent):
        notification_consumer.validate_event([], message)


def test_validate_event_unsupported_event_type():
    payload = valid_event_payload()
    payload["event_type"] = "PAYMENT_APPROVED"

    message = FakeMessage(payload=payload)

    with pytest.raises(
        notification_consumer.InvalidEvent,
        match="Unsupported event type",
    ):
        notification_consumer.validate_event(payload, message)


def test_validate_event_missing_required_fields():
    payload = {
        "event_id": EVENT_ID,
        "event_type": "ORDER_CONFIRMED",
        "order_id": ORDER_ID,
    }

    message = FakeMessage(payload=payload)

    with pytest.raises(
        notification_consumer.InvalidEvent,
        match="Missing event_id, order_id or customer_email",
    ):
        notification_consumer.validate_event(payload, message)


def test_validate_event_invalid_uuid():
    payload = valid_event_payload()
    payload["event_id"] = "invalid-event-id"

    message = FakeMessage(payload=payload)

    with pytest.raises(
        notification_consumer.InvalidEvent,
        match="Invalid event or order UUID",
    ):
        notification_consumer.validate_event(payload, message)


def test_validate_event_invalid_email():
    payload = valid_event_payload()
    payload["customer_email"] = "invalid-email"

    message = FakeMessage(payload=payload)

    with pytest.raises(
        notification_consumer.InvalidEvent,
        match="Invalid customer email",
    ):
        notification_consumer.validate_event(payload, message)


# RabbitMQ consumer processing tests


def test_process_valid_message_saves_and_acknowledges(
    consumer_db,
):
    message = FakeMessage(payload=valid_event_payload())

    asyncio.run(notification_consumer.process_message(message))

    assert message.acked is True
    assert message.rejected is False
    assert message.nacked is False

    with consumer_db() as db:
        notification = (
            db.query(Notification).filter(Notification.event_id == EVENT_ID).one()
        )

        assert notification.order_id == ORDER_ID
        assert notification.recipient == "customer@example.com"
        assert notification.status == "RECORDED"
        assert "1598.00 INR" in notification.message


def test_process_duplicate_event_acknowledges_without_duplicate(
    consumer_db,
):
    first_message = FakeMessage(payload=valid_event_payload())

    second_message = FakeMessage(payload=valid_event_payload())

    asyncio.run(notification_consumer.process_message(first_message))

    asyncio.run(notification_consumer.process_message(second_message))

    assert first_message.acked is True
    assert second_message.acked is True

    with consumer_db() as db:
        count = db.query(Notification).filter(Notification.event_id == EVENT_ID).count()

        assert count == 1


def test_process_invalid_json_rejects_without_requeue():
    message = FakeMessage(raw_body=b"this is not valid JSON")

    asyncio.run(notification_consumer.process_message(message))

    assert message.rejected is True
    assert message.reject_requeue is False
    assert message.acked is False


def test_process_unsupported_event_rejects_without_requeue():
    payload = valid_event_payload()
    payload["event_type"] = "PAYMENT_APPROVED"

    message = FakeMessage(payload=payload)

    asyncio.run(notification_consumer.process_message(message))

    assert message.rejected is True
    assert message.reject_requeue is False


def test_process_database_failure_requeues_message(monkeypatch):
    class FailingSession:
        def add(self, notification):
            pass

        def commit(self):
            raise RuntimeError("Simulated database failure")

        def rollback(self):
            pass

        def close(self):
            pass

    monkeypatch.setattr(
        notification_consumer,
        "SessionLocal",
        lambda: FailingSession(),
    )

    message = FakeMessage(payload=valid_event_payload())

    asyncio.run(notification_consumer.process_message(message))

    assert message.nacked is True
    assert message.nack_requeue is True
    assert message.acked is False
