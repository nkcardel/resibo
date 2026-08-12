# Receipt extraction accuracy fixtures

Add real sample receipt photos here to measure whether prompt/model changes to
`ledger/services/receipt_extraction.py` actually improve accuracy. Not synthetic
images — the point is to exercise real handwriting, lighting, and print quality.

For each image, add a matching `<name>.expected.json` with the known-correct
extraction:

```json
{
  "transaction_type": "sale",
  "payment_method": "cash",
  "total_amount": 125.00,
  "line_items": [
    {"name": "Coke 1.5L", "quantity": 1, "unit_price": 65.00},
    {"name": "Lucky Me Pancit Canton", "quantity": 5, "unit_price": 12.00}
  ]
}
```

All fields are optional — omit any you don't want checked (e.g. skip
`total_amount` for a receipt where it's illegible).

Run the eval:

```
python manage.py eval_receipt_extraction
```

This makes real OpenAI API calls (billed) and is not part of the automated
test suite — run it manually when you want to check accuracy before/after a
change.
