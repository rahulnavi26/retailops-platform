import os
from pathlib import Path

import httpx
from dotenv import load_dotenv

# Load Order Service environment configuration.
SERVICE_DIR = Path(__file__).resolve().parents[1]
load_dotenv(SERVICE_DIR / ".env")

# URLs of other microservices.
CUSTOMER_SERVICE_URL = os.getenv(
    "CUSTOMER_SERVICE_URL",
    "http://127.0.0.1:8001",
).rstrip("/")

PRODUCT_SERVICE_URL = os.getenv(
    "PRODUCT_SERVICE_URL",
    "http://127.0.0.1:8002",
).rstrip("/")

REQUEST_TIMEOUT = 5.0


# Errors returned by downstream services.
class DownstreamServiceError(Exception):
    pass


class DownstreamResourceNotFound(Exception):
    pass


# Common HTTP GET helper.
def get_service_resource(url: str, service_name: str) -> dict:
    try:
        response = httpx.get(
            url,
            timeout=REQUEST_TIMEOUT,
        )

    except httpx.TimeoutException as exc:
        raise DownstreamServiceError(f"{service_name} service timed out") from exc

    except httpx.RequestError as exc:
        raise DownstreamServiceError(f"{service_name} service is unavailable") from exc

    if response.status_code == 404:
        raise DownstreamResourceNotFound(f"{service_name} resource was not found")

    if response.status_code >= 500:
        raise DownstreamServiceError(
            f"{service_name} returned HTTP {response.status_code}"
        )

    if response.status_code >= 400:
        raise DownstreamServiceError(
            f"{service_name} rejected the request: HTTP {response.status_code}"
        )

    try:
        data = response.json()
    except ValueError as exc:
        raise DownstreamServiceError(f"{service_name} returned invalid JSON") from exc

    if not isinstance(data, dict):
        raise DownstreamServiceError(f"{service_name} returned an unexpected response")

    return data


# Retrieve customer information.
def get_customer(customer_id: str) -> dict:
    url = f"{CUSTOMER_SERVICE_URL}/api/v1/customers/{customer_id}"

    customer = get_service_resource(
        url,
        "Customer",
    )

    if customer.get("id") != customer_id:
        raise DownstreamServiceError(
            "Customer Service returned a mismatched customer ID"
        )

    if not customer.get("email"):
        raise DownstreamServiceError("Customer response is missing an email address")

    return customer


# Retrieve product information.
def get_product(product_id: str) -> dict:
    url = f"{PRODUCT_SERVICE_URL}/api/v1/products/{product_id}"

    product = get_service_resource(
        url,
        "Product",
    )

    if product.get("id") != product_id:
        raise DownstreamServiceError("Product Service returned a mismatched product ID")

    if "price" not in product or "available_quantity" not in product:
        raise DownstreamServiceError("Product response is missing required fields")

    return product


# Represents an inventory conflict, such as insufficient stock.
class DownstreamConflict(Exception):
    pass


# Common POST helper for Product Service inventory operations.


def post_product_command(
    path: str,
    payload: dict | None = None,
) -> list[dict]:

    url = f"{PRODUCT_SERVICE_URL}{path}"

    try:
        if payload is None:
            response = httpx.post(
                url,
                timeout=REQUEST_TIMEOUT,
            )
        else:
            response = httpx.post(
                url,
                json=payload,
                timeout=REQUEST_TIMEOUT,
            )

    except httpx.TimeoutException as exc:
        raise DownstreamServiceError(
            "Product Service request timed out; outcome may be unknown"
        ) from exc

    except httpx.RequestError as exc:
        raise DownstreamServiceError("Product Service is unavailable") from exc

    # Handle error responses separately.
    if response.status_code >= 400:
        try:
            error_data = response.json()
        except ValueError:
            error_data = None

        if isinstance(error_data, dict):
            detail = error_data.get(
                "detail",
                "Product Service request failed",
            )
        else:
            detail = f"Product Service returned HTTP {response.status_code}"

        if response.status_code == 404:
            raise DownstreamResourceNotFound(str(detail))

        if response.status_code == 409:
            raise DownstreamConflict(str(detail))

        raise DownstreamServiceError(f"{detail} (HTTP {response.status_code})")

    # Successful Product Service responses are JSON lists.
    try:
        data = response.json()
    except ValueError as exc:
        raise DownstreamServiceError("Product Service returned invalid JSON") from exc

    if not isinstance(data, list):
        raise DownstreamServiceError("Product Service returned an unexpected response")

    return data


# Reserve stock for an order.
def reserve_stock(
    order_id: str,
    items: list[dict],
) -> list[dict]:

    return post_product_command(
        "/api/v1/products/reservations",
        payload={
            "order_id": order_id,
            "items": items,
        },
    )


# Confirm a stock reservation.
def confirm_reservation(order_id: str) -> list[dict]:

    return post_product_command(f"/api/v1/products/reservations/{order_id}/confirm")


# Release a stock reservation.
def release_reservation(order_id: str) -> list[dict]:

    return post_product_command(f"/api/v1/products/reservations/{order_id}/release")


# Payment Service URL.
PAYMENT_SERVICE_URL = os.getenv(
    "PAYMENT_SERVICE_URL",
    "http://127.0.0.1:8004",
).rstrip("/")


# Authorize a mock payment through Payment Service.


def authorize_payment(
    order_id: str,
    amount: str,
    currency: str,
    payment_method_token: str,
    idempotency_key: str,
) -> dict:

    url = f"{PAYMENT_SERVICE_URL}/api/v1/payments"

    try:
        response = httpx.post(
            url,
            headers={"Idempotency-Key": idempotency_key},
            json={
                "order_id": order_id,
                "amount": amount,
                "currency": currency,
                "payment_method_token": payment_method_token,
            },
            timeout=REQUEST_TIMEOUT,
        )

    except httpx.TimeoutException as exc:
        raise DownstreamServiceError(
            "Payment timed out. Outcome may be unknown. "
            "Reuse the same idempotency key for reconciliation."
        ) from exc

    except httpx.RequestError as exc:
        raise DownstreamServiceError("Payment Service is unavailable") from exc

    try:
        data = response.json()
    except ValueError as exc:
        raise DownstreamServiceError("Payment Service returned invalid JSON") from exc

    if not isinstance(data, dict):
        raise DownstreamServiceError("Payment Service returned an unexpected response")

    detail = data.get("detail", "Payment request failed")

    # A declined payment is a valid business result.
    if response.status_code == 402:
        if data.get("status") != "DECLINED":
            raise DownstreamServiceError("Invalid payment decline response")
        return data

    # Successful payment authorization.
    if response.status_code == 201:
        if data.get("status") != "APPROVED":
            raise DownstreamServiceError("Invalid payment approval response")
        return data

    if response.status_code == 409:
        raise DownstreamConflict(str(detail))

    if response.status_code >= 500:
        raise DownstreamServiceError(
            "Payment Service failed. Payment outcome may be unknown. "
            "Reuse the same idempotency key."
        )

    if response.status_code >= 400:
        raise DownstreamServiceError(f"{detail} (HTTP {response.status_code})")

    raise DownstreamServiceError(
        f"Unexpected Payment Service status: {response.status_code}"
    )
