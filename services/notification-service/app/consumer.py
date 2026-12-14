import asyncio
import json
import logging
import os
from uuid import UUID

import aio_pika
from sqlalchemy.exc import IntegrityError

from app.database import SessionLocal
from app.models import Notification

# RabbitMQ configuration
RABBITMQ_EXCHANGE = os.getenv(
    "RABBITMQ_EXCHANGE",
    "retailops.events",
)

QUEUE_NAME = "notifications.order-confirmed"
ROUTING_KEY = "order.confirmed"

DLX_NAME = "retailops.dead-letter"
DLQ_NAME = "notifications.order-confirmed.dlq"


# Logging configuration
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)

logger = logging.getLogger("notification-consumer")


class InvalidEvent(Exception):
    """Raised when an incoming event is invalid."""


def validate_event(payload, message):
    """Validate and extract notification event information."""

    if not isinstance(payload, dict):
        raise InvalidEvent("Event payload must be a JSON object")

    event_type = message.type or payload.get("event_type")

    if event_type != "ORDER_CONFIRMED":
        raise InvalidEvent("Unsupported event type")

    event_id = payload.get("event_id") or message.message_id
    order_id = payload.get("order_id")
    recipient = payload.get("customer_email")

    if not event_id or not order_id or not recipient:
        raise InvalidEvent("Missing event_id, order_id or customer_email")

    # Validate UUID formats
    try:
        UUID(str(event_id))
        UUID(str(order_id))
    except ValueError as exc:
        raise InvalidEvent("Invalid event or order UUID") from exc

    if not isinstance(recipient, str) or "@" not in recipient:
        raise InvalidEvent("Invalid customer email")

    amount = payload.get("amount")
    currency = payload.get("currency", "INR")

    if amount is not None:
        notification_text = (
            f"Your order {order_id} has been confirmed. "
            f"Order total: {amount} {currency}."
        )
    else:
        notification_text = f"Your order {order_id} has been confirmed."

    return {
        "event_id": str(event_id),
        "order_id": str(order_id),
        "recipient": recipient,
        "message": notification_text,
    }


async def process_message(message):
    """Save notification and acknowledge only after database commit."""

    # Step 1: Read and validate message
    try:
        payload = json.loads(message.body.decode("utf-8"))
        event = validate_event(payload, message)

    except (ValueError, UnicodeDecodeError, InvalidEvent):
        logger.exception("Invalid RabbitMQ event")
        await message.reject(requeue=False)
        return

    # Step 2: Save notification to PostgreSQL
    db = SessionLocal()

    try:
        notification = Notification(
            event_id=event["event_id"],
            order_id=event["order_id"],
            recipient=event["recipient"],
            message=event["message"],
            status="RECORDED",
        )

        db.add(notification)
        db.commit()

        logger.info(
            "Notification recorded for order %s",
            event["order_id"],
        )

        # Step 3: Acknowledge after successful database commit
        await message.ack()

    except IntegrityError:
        db.rollback()

        # Unique event_id means this event was already processed.
        existing = (
            db.query(Notification)
            .filter(Notification.event_id == event["event_id"])
            .first()
        )

        if existing:
            logger.info(
                "Duplicate event ignored: %s",
                event["event_id"],
            )

            await message.ack()
        else:
            logger.exception("Database integrity error")
            await message.nack(requeue=True)

    except Exception:
        db.rollback()

        logger.exception("Notification processing failed; requeuing message")

        await message.nack(requeue=True)

    finally:
        db.close()


async def run_consumer():
    """Connect to RabbitMQ and listen for order events."""

    rabbitmq_url = os.getenv("RABBITMQ_URL")

    if not rabbitmq_url:
        raise RuntimeError("RABBITMQ_URL is missing")

    connection = await aio_pika.connect_robust(rabbitmq_url)

    async with connection:
        channel = await connection.channel()

        # Process a maximum of 10 unacknowledged messages.
        await channel.set_qos(prefetch_count=10)

        # Main topic exchange
        exchange = await channel.declare_exchange(
            RABBITMQ_EXCHANGE,
            type=aio_pika.ExchangeType.TOPIC,
            durable=True,
        )

        # Dead-letter exchange
        dead_letter_exchange = await channel.declare_exchange(
            DLX_NAME,
            type=aio_pika.ExchangeType.DIRECT,
            durable=True,
        )

        # Dead-letter queue
        dead_letter_queue = await channel.declare_queue(
            DLQ_NAME,
            durable=True,
        )

        await dead_letter_queue.bind(
            dead_letter_exchange,
            routing_key="invalid",
        )

        # Main notification queue
        queue = await channel.declare_queue(
            QUEUE_NAME,
            durable=True,
            arguments={
                "x-dead-letter-exchange": DLX_NAME,
                "x-dead-letter-routing-key": "invalid",
            },
        )

        # Bind queue to order confirmation events
        await queue.bind(
            exchange,
            routing_key=ROUTING_KEY,
        )

        logger.info("RabbitMQ connected successfully")
        logger.info("Exchange: %s", RABBITMQ_EXCHANGE)
        logger.info("Queue: %s", QUEUE_NAME)
        logger.info("Routing key: %s", ROUTING_KEY)
        logger.info("Waiting for order confirmation events...")

        await queue.consume(process_message)

        # Keep worker running
        await asyncio.Future()


if __name__ == "__main__":
    try:
        asyncio.run(run_consumer())

    except KeyboardInterrupt:
        logger.info("Notification Consumer stopped")
