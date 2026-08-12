import difflib
import json
from decimal import Decimal
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from ledger.services.receipt_extraction import extract_receipt

TOLERANCE = Decimal("0.01")
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}


def _diff(expected: dict, actual) -> list[str]:
    mismatches = []

    if "transaction_type" in expected and actual.transaction_type.value != expected["transaction_type"]:
        mismatches.append(
            f"transaction_type: expected {expected['transaction_type']!r}, got {actual.transaction_type.value!r}"
        )

    if "payment_method" in expected and actual.payment_method.value != expected["payment_method"]:
        mismatches.append(
            f"payment_method: expected {expected['payment_method']!r}, got {actual.payment_method.value!r}"
        )

    if expected.get("total_amount") is not None:
        expected_total = Decimal(str(expected["total_amount"]))
        actual_total = actual.total_amount
        if actual_total is None or abs(actual_total - expected_total) > TOLERANCE:
            mismatches.append(f"total_amount: expected {expected_total}, got {actual_total}")

    expected_items = sorted(expected.get("line_items", []), key=lambda i: i["name"].lower())
    actual_items = sorted(actual.line_items, key=lambda i: i.name.lower())

    if len(expected_items) != len(actual_items):
        mismatches.append(f"line_items: expected {len(expected_items)} items, got {len(actual_items)}")

    for exp_item, act_item in zip(expected_items, actual_items):
        name_ratio = difflib.SequenceMatcher(None, exp_item["name"].lower(), act_item.name.lower()).ratio()
        if name_ratio < 0.6:
            mismatches.append(f"line_item name: expected {exp_item['name']!r}, got {act_item.name!r}")

        expected_qty = Decimal(str(exp_item["quantity"]))
        if abs(act_item.quantity - expected_qty) > TOLERANCE:
            mismatches.append(
                f"line_item {exp_item['name']!r} quantity: expected {expected_qty}, got {act_item.quantity}"
            )

        expected_price = Decimal(str(exp_item["unit_price"]))
        if abs(act_item.unit_price - expected_price) > TOLERANCE:
            mismatches.append(
                f"line_item {exp_item['name']!r} unit_price: expected {expected_price}, got {act_item.unit_price}"
            )

    return mismatches


class Command(BaseCommand):
    help = (
        "Run receipt extraction against a directory of sample receipt images and compare "
        "the results to known-correct expected JSON, to measure extraction accuracy. "
        "Makes real OpenAI API calls — run manually, not part of the automated test suite."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--fixtures-dir",
            default="ledger/tests/fixtures/receipts",
            help="Directory containing receipt images paired with <name>.expected.json files.",
        )

    def handle(self, *args, **options):
        fixtures_dir = Path(options["fixtures_dir"])
        if not fixtures_dir.is_dir():
            raise CommandError(f"Fixtures directory not found: {fixtures_dir}")

        image_paths = sorted(p for p in fixtures_dir.iterdir() if p.suffix.lower() in IMAGE_SUFFIXES)
        if not image_paths:
            raise CommandError(
                f"No receipt images found in {fixtures_dir}. "
                "Add sample images with matching <name>.expected.json files — "
                "see ledger/tests/fixtures/receipts/README.md."
            )

        results = []
        for image_path in image_paths:
            expected_path = image_path.with_name(image_path.stem + ".expected.json")
            if not expected_path.exists():
                self.stdout.write(self.style.WARNING(f"Skipping {image_path.name}: no {expected_path.name}"))
                continue

            expected = json.loads(expected_path.read_text())
            with image_path.open("rb") as image_file:
                actual = extract_receipt(image_file)

            mismatches = _diff(expected, actual)
            results.append(mismatches)

            if mismatches:
                self.stdout.write(self.style.ERROR(f"FAIL {image_path.name}"))
                for line in mismatches:
                    self.stdout.write(f"    - {line}")
            else:
                self.stdout.write(self.style.SUCCESS(f"PASS {image_path.name}"))

        passed = sum(1 for mismatches in results if not mismatches)
        total = len(results)
        self.stdout.write("")
        self.stdout.write(f"{passed}/{total} fixtures passed" if total else "No fixtures evaluated.")
