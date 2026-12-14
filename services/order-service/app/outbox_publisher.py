import asyncio
import json
import logging
import os
from datetime import UTC, datetime

import aio_pika
from sqlalchemy import select

from app.database import SessionLocal
from app.models import OutboxEvent

# -------------------------------
# Configuration
# -------------------------------

EXCHANGE_NAME = os.getenv(
    "RABBITMQ_EXCHANGE",
    "retailops.events",
)

POLL_INTERVAL = float(os.getenv("OUTBOX_POLL_INTERVAL_SECONDS", "2"))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)

logger = logging.getLogger("outbox-publisher")


# -------------------------------
# Publish one pending event
# -------------------------------


async def publish_next_event(exchange) -> bool:
    db = SessionLocal()
    published_event_id = None

    try:
        with db.begin():
            statement = (
                select(OutboxEvent)
                .where(OutboxEvent.published_at.is_(None))
                .order_by(OutboxEvent.created_at.asc())
                .with_for_update(skip_locked=True)
                .limit(1)
            )

            event = db.execute(statement).scalar_one_or_none()

            if event is None:
                return False

            payload = event.payload

            if not isinstance(payload, dict):
                payload = {"data": payload}

            event_type = str(event.event_type)

            event_id = str(payload.get("event_id") or event.id)

            # ORDER_CONFIRMED becomes order.confirmed
            routing_key = event_type.lower().replace("_", ".")

            message_body = json.dumps(
                payload,
                default=str,
                separators=(",", ":"),
            ).encode("utf-8")

            message = aio_pika.Message(
                body=message_body,
                content_type="application/json",
                delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
                message_id=event_id,
                type=event_type,
            )

            # Wait for RabbitMQ confirmation.
            # Mandatory routing prevents silent message loss
            # when no queue is bound to this routing key.
            await exchange.publish(
                message,
                routing_key=routing_key,
                mandatory=True,
            )

            # Update only after successful broker confirmation.
            event.published_at = datetime.now(UTC)

            published_event_id = event_id

        logger.info(
            "Published event successfully: %s",
            published_event_id,
        )

        return True

    finally:
        db.close()


# -------------------------------
# Publisher worker
# -------------------------------


async def run_publisher():
    rabbitmq_url = os.getenv("RABBITMQ_URL")

    if not rabbitmq_url:
        raise RuntimeError("RABBITMQ_URL is missing from Order Service .env")

    connection = await aio_pika.connect_robust(rabbitmq_url)

    async with connection:
        channel = await connection.channel(
            publisher_confirms=True,
            on_return_raises=True,
        )

        exchange = await channel.declare_exchange(
            EXCHANGE_NAME,
            type=aio_pika.ExchangeType.TOPIC,
            durable=True,
        )

        logger.info(
            "Connected to RabbitMQ. Exchange: %s",
            EXCHANGE_NAME,
        )

        while True:
            try:
                published = await publish_next_event(exchange)

                if not published:
                    await asyncio.sleep(POLL_INTERVAL)

            except asyncio.CancelledError:
                raise

            except Exception:
                logger.exception("Outbox publishing failed. Will retry.")

                await asyncio.sleep(5)


if __name__ == "__main__":
    try:
        asyncio.run(run_publisher())

    except KeyboardInterrupt:
        logger.info("Outbox Publisher stopped.")
