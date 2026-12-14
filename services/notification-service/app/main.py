import asyncio
from contextlib import asynccontextmanager
from datetime import datetime

from fastapi import Depends, FastAPI, HTTPException, Query
from prometheus_fastapi_instrumentator import Instrumentator
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.consumer import run_consumer
from app.database import get_db
from app.models import Notification


@asynccontextmanager
async def lifespan(app: FastAPI):
    consumer_task = asyncio.create_task(
        run_consumer(),
        name="notification-consumer",
    )
    app.state.notification_consumer_task = consumer_task

    try:
        yield
    finally:
        consumer_task.cancel()
        await asyncio.gather(consumer_task, return_exceptions=True)


app = FastAPI(
    lifespan=lifespan,
    title="RetailOps Notification Service",
    description="Manages order confirmation notification records",
    version="1.0.0",
)

# Expose Prometheus metrics at /metrics.
Instrumentator().instrument(app).expose(app, include_in_schema=False)


# Response schema
class NotificationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    event_id: str
    order_id: str
    recipient: str
    message: str
    status: str
    created_at: datetime


# Root endpoint
@app.get("/")
def root():
    return {
        "service": "Notification Service",
        "status": "running",
    }


# Liveness health check
@app.get("/health/live")
def health_live():
    return {
        "status": "alive",
        "service": "notification-service",
    }


# Readiness health check
@app.get("/health/ready")
def health_ready(db: Session = Depends(get_db)):
    try:
        db.execute(text("SELECT 1"))

        return {
            "status": "ready",
            "database": "connected",
        }

    except SQLAlchemyError:
        raise HTTPException(
            status_code=503,
            detail="Notification database unavailable",
        )


# List notifications
@app.get(
    "/api/v1/notifications",
    response_model=list[NotificationResponse],
)
def list_notifications(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    statement = (
        select(Notification)
        .order_by(Notification.created_at.desc())
        .offset(offset)
        .limit(limit)
    )

    return db.execute(statement).scalars().all()


# Retrieve one notification
@app.get(
    "/api/v1/notifications/{notification_id}",
    response_model=NotificationResponse,
)
def get_notification(
    notification_id: str,
    db: Session = Depends(get_db),
):
    notification = db.get(Notification, notification_id)

    if notification is None:
        raise HTTPException(
            status_code=404,
            detail="Notification not found",
        )

    return notification
