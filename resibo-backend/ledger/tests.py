from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from ledger.models import Store
from ledger.schemas import ExtractedLineItem, ReceiptExtraction
from ledger.schemas import TransactionType as ExtractedType
from ledger.services.ledger import save_receipt_extraction

User = get_user_model()


def _extraction(*, total_amount) -> ReceiptExtraction:
    return ReceiptExtraction(
        transaction_type=ExtractedType.SALE,
        line_items=[
            ExtractedLineItem(name="Coke 1.5L", quantity=Decimal("2"), unit_price=Decimal("40.00")),
        ],
        total_amount=total_amount,
    )


class SaveReceiptExtractionReconciliationTests(TestCase):
    def setUp(self):
        user = User.objects.create_user(username="vendor", password="testpass123")
        self.store = Store.objects.create(owner=user, name="Test Tindahan")

    def test_flags_review_when_total_does_not_match_line_items(self):
        transaction = save_receipt_extraction(
            store=self.store,
            extraction=_extraction(total_amount=Decimal("100.00")),
            receipt_image=None,
        )

        self.assertTrue(transaction.needs_review)

    def test_does_not_flag_review_when_total_matches_line_items(self):
        transaction = save_receipt_extraction(
            store=self.store,
            extraction=_extraction(total_amount=Decimal("80.00")),
            receipt_image=None,
        )

        self.assertFalse(transaction.needs_review)

    def test_does_not_flag_review_when_receipt_has_no_total(self):
        transaction = save_receipt_extraction(
            store=self.store,
            extraction=_extraction(total_amount=None),
            receipt_image=None,
        )

        self.assertFalse(transaction.needs_review)
        self.assertEqual(transaction.total_amount, Decimal("80.00"))


class TransactionsNeedingReviewViewTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="vendor", password="testpass123")
        self.store = Store.objects.create(owner=self.user, name="Test Tindahan")
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_lists_only_flagged_transactions_for_the_authenticated_users_store(self):
        flagged = save_receipt_extraction(
            store=self.store,
            extraction=_extraction(total_amount=Decimal("100.00")),
            receipt_image=None,
        )
        save_receipt_extraction(
            store=self.store,
            extraction=_extraction(total_amount=Decimal("80.00")),
            receipt_image=None,
        )

        response = self.client.get("/api/transactions/needs-review/")

        self.assertEqual(response.status_code, 200)
        ids = [item["id"] for item in response.data]
        self.assertEqual(ids, [flagged.id])

    def test_requires_authentication(self):
        self.client.force_authenticate(user=None)

        response = self.client.get("/api/transactions/needs-review/")

        self.assertEqual(response.status_code, 401)
