from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from ledger.models import InventoryItem, LineItem, Store, Transaction, TransactionType
from ledger.schemas import ReceiptExtraction, TransactionType as ExtractedType


def get_or_create_default_store(user) -> Store:
    store, _ = Store.objects.get_or_create(
        owner=user,
        defaults={"name": f"{user.username}'s Tindahan"},
    )
    return store


def _map_transaction_type(extracted_type: ExtractedType) -> str:
    return extracted_type.value


def _map_payment_method(extracted_payment_method) -> str:
    return extracted_payment_method.value


def _line_total(quantity: Decimal, unit_price: Decimal) -> Decimal:
    return quantity * unit_price


def _apply_inventory_change(
    store: Store,
    transaction_type: str,
    item_name: str,
    quantity: Decimal,
    multiplier: Decimal = Decimal("1"),
) -> None:
    inventory_item, _ = InventoryItem.objects.get_or_create(
        store=store,
        name=item_name,
        defaults={"quantity_on_hand": Decimal("0")},
    )

    if transaction_type == TransactionType.SALE:
        inventory_item.quantity_on_hand -= quantity * multiplier
    elif transaction_type == TransactionType.RESTOCK:
        inventory_item.quantity_on_hand += quantity * multiplier

    inventory_item.save(update_fields=["quantity_on_hand", "updated_at"])


@transaction.atomic
def save_receipt_extraction(
    *,
    store: Store,
    extraction: ReceiptExtraction,
    receipt_image,
    extraction_raw: dict | None = None,
) -> Transaction:
    transaction_type = _map_transaction_type(extraction.transaction_type)
    recorded_at = extraction.recorded_at or timezone.now()

    line_items_sum = sum(
        _line_total(item.quantity, item.unit_price)
        for item in extraction.line_items
    )

    total_amount = extraction.total_amount
    totals_mismatch = False
    if total_amount is None:
        total_amount = line_items_sum
    else:
        totals_mismatch = abs(total_amount - line_items_sum) > Decimal("0.01")

    ledger_transaction = Transaction.objects.create(
        store=store,
        transaction_type=transaction_type,
        payment_method=_map_payment_method(extraction.payment_method),
        invoice_number=(extraction.invoice_number or "").strip(),
        total_amount=total_amount,
        notes=extraction.notes or "",
        receipt_image=receipt_image,
        recorded_at=recorded_at,
        extraction_raw=extraction_raw,
        needs_review=True,
        totals_mismatch=totals_mismatch,
        line_items_total=line_items_sum,
    )

    for item in extraction.line_items:
        LineItem.objects.create(
            transaction=ledger_transaction,
            name=item.name.strip(),
            quantity=item.quantity,
            unit_price=item.unit_price,
            line_total=_line_total(item.quantity, item.unit_price),
        )

        if transaction_type in {TransactionType.SALE, TransactionType.RESTOCK}:
            _apply_inventory_change(
                store=store,
                transaction_type=transaction_type,
                item_name=item.name.strip(),
                quantity=item.quantity,
            )

    return ledger_transaction


@transaction.atomic
def apply_line_item_corrections(
    *,
    ledger_transaction: Transaction,
    corrections: dict[int, dict],
    recorded_at,
) -> None:
    """Save vendor-corrected line items and move stock counted under a stale name/quantity to the corrected one."""
    line_items = list(ledger_transaction.line_items.all())

    for item in line_items:
        correction = corrections[item.pk]
        old_name = item.name
        old_quantity = item.quantity

        item.name = correction["name"]
        item.quantity = correction["quantity"]
        item.unit_price = correction["unit_price"]
        item.line_total = _line_total(item.quantity, item.unit_price)

        if ledger_transaction.transaction_type in {TransactionType.SALE, TransactionType.RESTOCK}:
            _apply_inventory_change(
                store=ledger_transaction.store,
                transaction_type=ledger_transaction.transaction_type,
                item_name=old_name,
                quantity=old_quantity,
                multiplier=Decimal("-1"),
            )
            _apply_inventory_change(
                store=ledger_transaction.store,
                transaction_type=ledger_transaction.transaction_type,
                item_name=item.name,
                quantity=item.quantity,
            )

    LineItem.objects.bulk_update(line_items, ["name", "quantity", "unit_price", "line_total"])

    corrected_total = sum(item.line_total for item in line_items)
    ledger_transaction.recorded_at = recorded_at
    ledger_transaction.total_amount = corrected_total
    ledger_transaction.line_items_total = corrected_total
    ledger_transaction.totals_mismatch = False
    ledger_transaction.pending_approval = True
    ledger_transaction.save(
        update_fields=[
            "recorded_at",
            "total_amount",
            "line_items_total",
            "totals_mismatch",
            "pending_approval",
        ]
    )
