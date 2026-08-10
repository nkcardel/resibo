from django.contrib import admin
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
        "transaction_type",
        "payment_method",
        "total_amount",
        "needs_review",
        "pending_approval",
        "deleted_at",
        "recorded_at",
        "created_at",
    ]
    list_filter = [
        "transaction_type",
        "payment_method",
        "needs_review",
        "pending_approval",
        ("deleted_at", admin.EmptyFieldListFilter),
        "store",
    ]
    search_fields = ["invoice_number"]
    inlines = [LineItemInline]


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
