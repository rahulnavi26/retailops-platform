
#!/usr/bin/env bash
set -Eeuo pipefail

# Find the project root directory.
PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_ROOT"

# Python executable can be overridden if needed.
PYTHON="${PYTHON:-python3}"

# Check that pytest is available.
if ! "$PYTHON" -m pytest --version >/dev/null 2>&1; then
    echo "ERROR: pytest is not installed for $PYTHON."
    echo "Activate your project virtual environment and install requirements-dev.txt."
    exit 1
fi

# Run each service test suite in a separate pytest process.
SERVICES=(
    customer-service
    product-service
    order-service
    payment-service
    notification-service
)

echo "======================================"
echo "   RETAILOPS SERVICE TEST EXECUTION"
echo "======================================"

for SERVICE in "${SERVICES[@]}"; do
    echo
    echo "Testing: $SERVICE"
    echo "--------------------------------------"

    "$PYTHON" -m pytest -q "services/$SERVICE/tests"

    echo "PASS: $SERVICE"
done

echo
echo "======================================"
echo "   ALL SERVICE TEST SUITES PASSED"
echo "======================================"
