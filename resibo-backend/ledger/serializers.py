from django.core.exceptions import ValidationError
from rest_framework import serializers

from ledger.models import InventoryItem, LineItem, Transaction


def validate_receipt_file(value):
    """Shared by ReceiptUploadSerializer and the plain-Django web upload view."""
    content_type = getattr(value, "content_type", "") or ""
    if content_type != "application/pdf" and not content_type.startswith("image/"):
        raise ValidationError("Upload a receipt photo or a PDF.")
    return value


class LineItemSerializer(serializers.ModelSerializer):
    class Meta:
        model = LineItem
        fields = ["id", "name", "quantity", "unit_price", "line_total"]


class TransactionSerializer(serializers.ModelSerializer):
    line_items = LineItemSerializer(many=True, read_only=True)

    class Meta:
        model = Transaction
        fields = [
            "id",
            "transaction_type",
            "payment_method",
            "invoice_number",
            "total_amount",
            "notes",
            "receipt_image",
            "recorded_at",
            "created_at",
            "needs_review",
            "line_items",
        ]


class InventoryItemSerializer(serializers.ModelSerializer):
    is_low_stock = serializers.BooleanField(read_only=True)

    class Meta:
        model = InventoryItem
        fields = [
            "id",
            "name",
            "quantity_on_hand",
            "low_stock_threshold",
            "is_low_stock",
            "updated_at",
        ]


class ReceiptUploadSerializer(serializers.Serializer):
    image = serializers.FileField(validators=[validate_receipt_file])
    store_id = serializers.IntegerField(required=False)
    store_name = serializers.CharField(required=False, allow_blank=True, max_length=200)
