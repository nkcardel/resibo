from django.conf import settings
from django.db import models


class Store(models.Model):
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="stores",
    )
    name = models.CharField(max_length=200)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name


class TransactionType(models.TextChoices):
    SALE = "sale", "Sale"
    EXPENSE = "expense", "Expense"
    RESTOCK = "restock", "Restock"


class PaymentMethod(models.TextChoices):
    CASH = "cash", "Cash"
    CARD = "card", "Debit/Credit Card"
    EWALLET = "ewallet", "E-Wallet"
    QR_PH = "qr_ph", "QR Ph"
    BANK_TRANSFER = "bank_transfer", "Bank Transfer"


class Transaction(models.Model):
    store = models.ForeignKey(
        Store,
        on_delete=models.CASCADE,
        related_name="transactions",
    )
    transaction_type = models.CharField(
        max_length=20,
        choices=TransactionType.choices,
        default=TransactionType.SALE,
    )
    payment_method = models.CharField(
        max_length=20,
        choices=PaymentMethod.choices,
        default=PaymentMethod.CASH,
    )
    total_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
    )
    invoice_number = models.CharField(
        max_length=100,
        blank=True,
        default="",
        help_text="Invoice / sales invoice number printed on the receipt, if any.",
    )
    notes = models.TextField(blank=True)
    receipt_image = models.FileField(
        upload_to="receipts/%Y/%m/",
        null=True,
        blank=True,
    )
    recorded_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)
    extraction_raw = models.JSONField(null=True, blank=True)
    needs_review = models.BooleanField(
        default=True,
        help_text="Every new receipt upload starts here until a vendor reviews (and corrects, if needed) its line items.",
    )
    pending_approval = models.BooleanField(
        default=False,
        help_text="Line items were corrected and are awaiting admin approval.",
    )
    totals_mismatch = models.BooleanField(
        default=False,
        help_text="Extracted line items don't sum to the extracted total — likely a misread receipt.",
    )
    line_items_total = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Sum of the line items' amounts, stored alongside total_amount so a mismatch can be explained without re-summing.",
    )
    deleted_at = models.DateTimeField(
        null=True,
        blank=True,
        default=None,
        help_text="Timestamp the transaction was deleted. Null means it's not deleted. Kept in the database for records but hidden from the dashboard.",
    )

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.get_transaction_type_display()} — {self.store.name}"

    @property
    def totals_discrepancy(self):
        if self.total_amount is None or self.line_items_total is None:
            return None
        return abs(self.total_amount - self.line_items_total)

    @property
    def receipt_is_pdf(self) -> bool:
        return bool(self.receipt_image) and self.receipt_image.name.lower().endswith(".pdf")


class LineItem(models.Model):
    transaction = models.ForeignKey(
        Transaction,
        on_delete=models.CASCADE,
        related_name="line_items",
    )
    name = models.CharField(max_length=200)
    quantity = models.DecimalField(max_digits=10, decimal_places=2, default=1)
    unit_price = models.DecimalField(max_digits=12, decimal_places=2)
    line_total = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
    )

    class Meta:
        ordering = ["id"]

    def __str__(self) -> str:
        return f"{self.name} x {self.quantity}"


class InventoryItem(models.Model):
    store = models.ForeignKey(
        Store,
        on_delete=models.CASCADE,
        related_name="inventory_items",
    )
    name = models.CharField(max_length=200)
    quantity_on_hand = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0,
    )
    low_stock_threshold = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=5,
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(
                fields=["store", "name"],
                name="unique_inventory_item_per_store",
            )
        ]

    def __str__(self) -> str:
        return f"{self.name} ({self.quantity_on_hand})"

    @property
    def is_low_stock(self) -> bool:
        return self.quantity_on_hand <= self.low_stock_threshold
