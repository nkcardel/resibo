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
        "transaction_type",
        "total_amount",
        "needs_review",
        "recorded_at",
        "created_at",
    ]
    list_filter = ["transaction_type", "needs_review", "store"]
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
