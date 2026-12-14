from pydantic import BaseModel, Field, model_validator


# One product inside an order
class OrderItemCreate(BaseModel):
    product_id: str = Field(
        min_length=36,
        max_length=36,
    )

    quantity: int = Field(
        gt=0,
        le=1000,
    )


# Request body for creating an order
class OrderCreateRequest(BaseModel):
    customer_id: str = Field(
        min_length=36,
        max_length=36,
    )

    items: list[OrderItemCreate] = Field(
        min_length=1,
        max_length=50,
    )

    # Mock payment token only.
    # Never provide real card details.
    payment_method_token: str = Field(
        min_length=1,
        max_length=120,
    )

    # Prevent duplicate product entries in one order.
    @model_validator(mode="after")
    def validate_unique_products(self):
        product_ids = [item.product_id for item in self.items]

        if len(product_ids) != len(set(product_ids)):
            raise ValueError(
                "An order cannot contain duplicate product IDs. "
                "Combine their quantities into one item."
            )

        return self
