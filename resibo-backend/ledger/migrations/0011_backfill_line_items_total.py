from decimal import Decimal

from django.db import migrations


def backfill_line_items_total(apps, schema_editor):
    Transaction = apps.get_model("ledger", "Transaction")

    for txn in Transaction.objects.filter(line_items_total__isnull=True).iterator():
        items_sum = sum(
            (item.line_total if item.line_total is not None else item.quantity * item.unit_price)
            for item in txn.line_items.all()
        ) or Decimal("0")

        txn.line_items_total = items_sum
        if txn.total_amount is not None:
            txn.totals_mismatch = abs(txn.total_amount - items_sum) > Decimal("0.01")
        else:
            txn.totals_mismatch = False
        txn.save(update_fields=["line_items_total", "totals_mismatch"])


class Migration(migrations.Migration):

    dependencies = [
        ("ledger", "0010_transaction_line_items_total"),
    ]

    operations = [
        migrations.RunPython(backfill_line_items_total, migrations.RunPython.noop),
    ]
