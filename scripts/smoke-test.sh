#!/usr/bin/env bash
set -Eeuo pipefail

export BASE_URL="${BASE_URL:-http://localhost:8080}"

python3 - <<'PY'

import json
import os
import sys
import time
import uuid
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

BASE_URL = os.environ["BASE_URL"].rstrip("/")
RUN_ID = uuid.uuid4().hex
QUANTITY = 2
INITIAL_STOCK = 5
EXPECTED_STOCK = INITIAL_STOCK - QUANTITY


def api(method, path, payload=None, headers=None, expected_status=200):
    request_headers = {"Accept": "application/json"}

    if payload is not None:
        request_headers["Content-Type"] = "application/json"

    if headers:
        request_headers.update(headers)

    body = None
    if payload is not None:
        body = json.dumps(payload).encode("utf-8")

    request = Request(
        BASE_URL + path,
        data=body,
        headers=request_headers,
        method=method,
    )

    try:
        with urlopen(request, timeout=15) as response:
            status = response.status
            raw = response.read().decode("utf-8")
    except HTTPError as error:
        details = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(
            f"{method} {path}: HTTP {error.code}: {details}"
        ) from error
    except URLError as error:
        raise RuntimeError(
            f"Cannot reach {BASE_URL}: {error.reason}"
        ) from error

    if status != expected_status:
        raise RuntimeError(
            f"{method} {path}: expected HTTP {expected_status}, "
            f"received HTTP {status}: {raw}"
        )

    try:
        return json.loads(raw) if raw else None
    except json.JSONDecodeError as error:
        raise RuntimeError(
            f"{method} {path}: response was not valid JSON: {raw}"
        ) from error


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def main():
    print(f"RetailOps smoke test: {BASE_URL}")

    # 1. Create a unique customer.
    print("\n[1/6] Creating customer...")
    customer = api(
        "POST",
        "/api/v1/customers",
        payload={
            "full_name": "RetailOps Smoke Test",
            "email": f"smoke-{RUN_ID}@example.com",
        },
        expected_status=201,
    )

    customer_id = customer.get("id")
    require(customer_id, "Customer response did not contain an ID.")
    print(f"PASS: Customer created: {customer_id}")

    # 2. Create a unique product with known stock.
    print("\n[2/6] Creating product...")
    product = api(
        "POST",
        "/api/v1/products",
        payload={
            "sku": f"SMOKE-{RUN_ID[:12]}",
            "name": "RetailOps Smoke Test Product",
            "description": "Automated end-to-end test product",
            "price": "10.00",
            "stock_on_hand": INITIAL_STOCK,
        },
        expected_status=201,
    )

    product_id = product.get("id")
    require(product_id, "Product response did not contain an ID.")
    print(f"PASS: Product created: {product_id}")

    # 3. Create an order using an idempotency key.
    print("\n[3/6] Creating order...")
    order = api(
        "POST",
        "/api/v1/orders",
        payload={
            "customer_id": customer_id,
            "items": [
                {
                    "product_id": product_id,
                    "quantity": QUANTITY,
                }
            ],
            "payment_method_token": "tok_test_approved",
        },
        headers={"Idempotency-Key": f"smoke-{RUN_ID}"},
        expected_status=201,
    )

    order_id = order.get("id")
    payment_id = order.get("payment_id")

    require(order_id, "Order response did not contain an ID.")
    require(payment_id, "Order response did not contain a payment ID.")
    require(
        order.get("status") == "CONFIRMED",
        f"Expected CONFIRMED order, received: {order.get('status')}",
    )
    print(f"PASS: Order confirmed: {order_id}")

    # 4. Verify payment approval.
    print("\n[4/6] Verifying payment...")
    payment = api(
        "GET",
        f"/api/v1/payments/{payment_id}",
    )

    require(
        payment.get("status") == "APPROVED",
        f"Expected APPROVED payment, received: {payment.get('status')}",
    )
    print(f"PASS: Payment approved: {payment_id}")

    # 5. Verify that stock was committed.
    print("\n[5/6] Verifying inventory...")
    updated_product = api(
        "GET",
        f"/api/v1/products/{product_id}",
    )

    actual_stock = updated_product.get("stock_on_hand")
    require(
        actual_stock == EXPECTED_STOCK,
        f"Expected stock {EXPECTED_STOCK}, received {actual_stock}",
    )
    print(f"PASS: Stock reduced from {INITIAL_STOCK} to {actual_stock}")

    # 6. Wait for the asynchronous RabbitMQ notification.
    print("\n[6/6] Waiting for notification...")
    deadline = time.monotonic() + 60
    notification = None

    while time.monotonic() < deadline:
        notifications = api(
            "GET",
            "/api/v1/notifications",
        )

        require(
            isinstance(notifications, list),
            "Notification endpoint did not return a list.",
        )

        notification = next(
            (
                item for item in notifications
                if item.get("order_id") == order_id
            ),
            None,
        )

        if notification:
            break

        time.sleep(2)

    require(
        notification is not None,
        f"No notification was recorded for order {order_id} within 60 seconds.",
    )
    require(
        notification.get("status") == "RECORDED",
        f"Unexpected notification status: {notification.get('status')}",
    )

    print(f"PASS: Notification recorded: {notification.get('id')}")
    print("\n====================================")
    print("RETAILOPS END-TO-END SMOKE TEST: PASS")
    print("====================================")
    print(f"Customer ID: {customer_id}")
    print(f"Product ID:  {product_id}")
    print(f"Order ID:    {order_id}")
    print(f"Payment ID:  {payment_id}")


try:
    main()
except Exception as error:
    print(f"\nSMOKE TEST FAILED: {error}", file=sys.stderr)
    sys.exit(1)
PY
