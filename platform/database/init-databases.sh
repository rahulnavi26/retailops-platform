
#!/usr/bin/env bash
set -Eeuo pipefail

: "${POSTGRES_USER:?POSTGRES_USER is required}"

create_service_database() {
    local db_user="$1"
    local db_password_env="$2"
    local db_name="$3"

    : "${db_user:?Database username is required}"
    : "${db_name:?Database name is required}"

    if [[ -z "${!db_password_env:-}" ]]; then
        echo "ERROR: $db_password_env is required" >&2
        return 1
    fi

    echo "Initializing database: $db_name"

    psql \
        --username "$POSTGRES_USER" \
        --dbname postgres \
        --set=ON_ERROR_STOP=1 \
        --set=role_name="$db_user" \
        --set=database_name="$db_name" <<SQL

\\getenv role_password ${db_password_env}

SELECT format(
    'CREATE ROLE %I LOGIN PASSWORD %L',
    :'role_name',
    :'role_password'
)
WHERE NOT EXISTS (
    SELECT 1 FROM pg_roles WHERE rolname = :'role_name'
)
\\gexec

SELECT format(
    'ALTER ROLE %I WITH LOGIN PASSWORD %L',
    :'role_name',
    :'role_password'
)
\\gexec

SELECT format(
    'CREATE DATABASE %I OWNER %I',
    :'database_name',
    :'role_name'
)
WHERE NOT EXISTS (
    SELECT 1 FROM pg_database WHERE datname = :'database_name'
)
\\gexec

SELECT format(
    'ALTER DATABASE %I OWNER TO %I',
    :'database_name',
    :'role_name'
)
\\gexec

SQL

    echo "Completed: $db_name"
}

create_service_database "$CUSTOMER_DB_USER" CUSTOMER_DB_PASSWORD "$CUSTOMER_DB_NAME"
create_service_database "$PRODUCT_DB_USER" PRODUCT_DB_PASSWORD "$PRODUCT_DB_NAME"
create_service_database "$ORDER_DB_USER" ORDER_DB_PASSWORD "$ORDER_DB_NAME"
create_service_database "$PAYMENT_DB_USER" PAYMENT_DB_PASSWORD "$PAYMENT_DB_NAME"
create_service_database "$NOTIFICATION_DB_USER" NOTIFICATION_DB_PASSWORD "$NOTIFICATION_DB_NAME"

echo "All five RetailOps databases initialized successfully."
