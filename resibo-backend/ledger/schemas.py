from datetime import datetime
from decimal import Decimal
from enum import Enum

from pydantic import BaseModel, Field


class TransactionType(str, Enum):
    SALE = "sale"
    EXPENSE = "expense"
    RESTOCK = "restock"


class PaymentMethod(str, Enum):
    CASH = "cash"
    CARD = "card"
    EWALLET = "ewallet"
    QR_PH = "qr_ph"
    BANK_TRANSFER = "bank_transfer"


class ExtractedLineItem(BaseModel):
    name: str = Field(description="Product or expense name as shown on the receipt")
    quantity: Decimal = Field(default=Decimal("1"), gt=0)
    unit_price: Decimal = Field(ge=0)


class ReceiptExtraction(BaseModel):
    """Structured output contract for receipt photo extraction."""

    transaction_type: TransactionType = TransactionType.SALE
    payment_method: PaymentMethod = Field(
        default=PaymentMethod.CASH,
        description="How the transaction was paid for",
    )
    invoice_number: str | None = Field(
        default=None,
        description="Invoice or sales invoice number printed on the receipt, if any",
    )
    line_items: list[ExtractedLineItem] = Field(min_length=1)
    total_amount: Decimal | None = Field(
        default=None,
        description="Receipt total in PHP if visible",
    )
    recorded_at: datetime | None = Field(
        default=None,
        description="Transaction date/time from the receipt if visible",
    )
    notes: str | None = Field(
        default=None,
        description="Extra context or handwritten notes",
    )
