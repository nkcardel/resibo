from django.contrib import admin
from django.utils.html import format_html

from ledger.models import InventoryItem, LineItem, Store, Transaction


class LineItemInline(admin.TabularInline):
    model = LineItem
    extra = 0


@admin.register(Store)
class StoreAdmin(admin.ModelAdmin):
    list_display = ["name", "owner", "created_at"]
    search_fields = ["name", "owner__username"]


@admin.register(Transaction)
class TransactionAdmin(admin.ModelAdmin):
    list_display = [
        "store",
        "invoice_number",
        "receipt_photo",
        "transaction_type",
        "payment_method",
        "total_amount",
        "line_items_total",
        "needs_review",
        "totals_mismatch",
        "pending_approval",
        "deleted_at",
        "recorded_at",
        "created_at",
    ]
    list_filter = [
        "transaction_type",
        "payment_method",
        "needs_review",
        "totals_mismatch",
        "pending_approval",
        ("deleted_at", admin.EmptyFieldListFilter),
        "store",
    ]
    search_fields = ["invoice_number"]
    inlines = [LineItemInline]

    @admin.display(description="Receipt photo")
    def receipt_photo(self, obj):
        if not obj.receipt_image:
            return "—"
        # Same .url property the transaction detail page uses to fetch/display the
        # photo — a freshly-generated, time-limited signed S3 URL, not a stored one
        # (a stored URL would go stale once its signature expires).
        return format_html('<a href="{0}" target="_blank">{0}</a>', obj.receipt_image.url)


@admin.register(InventoryItem)
class InventoryItemAdmin(admin.ModelAdmin):
    list_display = [
        "store",
        "name",
        "quantity_on_hand",
        "low_stock_threshold",
        "updated_at",
    ]
    list_filter = ["store"]
