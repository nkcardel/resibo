from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from ledger.models import InventoryItem, Store, Transaction
from ledger.schemas import ExtractedLineItem, ReceiptExtraction
from ledger.schemas import TransactionType as ExtractedType
from ledger.serializers import ReceiptUploadSerializer
from ledger.services.ledger import save_receipt_extraction

User = get_user_model()


def _extraction(*, total_amount, invoice_number=None) -> ReceiptExtraction:
    return ReceiptExtraction(
        transaction_type=ExtractedType.SALE,
        invoice_number=invoice_number,
        line_items=[
            ExtractedLineItem(name="Coke 1.5L", quantity=Decimal("2"), unit_price=Decimal("40.00")),
        ],
        total_amount=total_amount,
    )


class SaveReceiptExtractionNeedsReviewTests(TestCase):
    def setUp(self):
        user = User.objects.create_user(username="vendor", password="testpass123")
        self.store = Store.objects.create(owner=user, name="Test Tindahan")

    def test_every_upload_needs_review_regardless_of_reconciliation(self):
        for total_amount in (Decimal("100.00"), Decimal("80.00"), None):
            with self.subTest(total_amount=total_amount):
                transaction = save_receipt_extraction(
                    store=self.store,
                    extraction=_extraction(total_amount=total_amount),
                    receipt_image=None,
                )

                self.assertTrue(transaction.needs_review)

    def test_falls_back_to_line_items_sum_when_receipt_has_no_total(self):
        transaction = save_receipt_extraction(
            store=self.store,
            extraction=_extraction(total_amount=None),
            receipt_image=None,
        )

        self.assertEqual(transaction.total_amount, Decimal("80.00"))

    def test_saves_the_invoice_number_when_extracted(self):
        transaction = save_receipt_extraction(
            store=self.store,
            extraction=_extraction(total_amount=Decimal("80.00"), invoice_number=" SI-00123 "),
            receipt_image=None,
        )

        self.assertEqual(transaction.invoice_number, "SI-00123")

    def test_invoice_number_defaults_to_blank_when_not_extracted(self):
        transaction = save_receipt_extraction(
            store=self.store,
            extraction=_extraction(total_amount=Decimal("80.00")),
            receipt_image=None,
        )

        self.assertEqual(transaction.invoice_number, "")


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
        verified = save_receipt_extraction(
            store=self.store,
            extraction=_extraction(total_amount=Decimal("80.00")),
            receipt_image=None,
        )
        verified.needs_review = False
        verified.save(update_fields=["needs_review"])

        response = self.client.get("/api/transactions/needs-review/")

        self.assertEqual(response.status_code, 200)
        ids = [item["id"] for item in response.data]
        self.assertEqual(ids, [flagged.id])

    def test_requires_authentication(self):
        self.client.force_authenticate(user=None)

        response = self.client.get("/api/transactions/needs-review/")

        self.assertEqual(response.status_code, 401)


class TransactionLineItemEditTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="vendor", password="testpass123")
        self.store = Store.objects.create(owner=self.user, name="Test Tindahan")
        self.client.force_login(self.user)
        self.transaction = save_receipt_extraction(
            store=self.store,
            extraction=_extraction(total_amount=Decimal("100.00")),
            receipt_image=None,
        )
        self.line_item = self.transaction.line_items.get()

    def _post_data(self, quantity, unit_price, name="Coke 1.5L", recorded_at=None):
        if recorded_at is None:
            recorded_at = self.transaction.recorded_at.date().isoformat()
        return {
            f"name_{self.line_item.pk}": name,
            f"quantity_{self.line_item.pk}": str(quantity),
            f"unit_price_{self.line_item.pk}": str(unit_price),
            "recorded_at": recorded_at,
        }

    def test_correcting_line_items_always_sends_it_to_pending_approval(self):
        self.assertTrue(self.transaction.needs_review)
        self.assertFalse(self.transaction.pending_approval)

        response = self.client.post(
            f"/transactions/{self.transaction.pk}/",
            self._post_data(quantity="2.5", unit_price="40.00"),
        )

        self.transaction.refresh_from_db()
        self.line_item.refresh_from_db()
        self.assertRedirects(response, f"/transactions/{self.transaction.pk}/")
        self.assertTrue(self.transaction.needs_review)
        self.assertTrue(self.transaction.pending_approval)
        self.assertEqual(self.line_item.quantity, Decimal("2.50"))
        self.assertEqual(self.line_item.line_total, Decimal("100.000"))

    def test_correcting_line_items_updates_the_transaction_total(self):
        response = self.client.post(
            f"/transactions/{self.transaction.pk}/",
            self._post_data(quantity="1", unit_price="950.00"),
        )

        self.transaction.refresh_from_db()
        self.assertRedirects(response, f"/transactions/{self.transaction.pk}/")
        self.assertTrue(self.transaction.pending_approval)
        self.assertEqual(self.transaction.total_amount, Decimal("950.00"))

    def test_renaming_a_line_item_moves_its_stock_to_the_new_inventory_name(self):
        # The sale of 2 "Coke 1.5L" (from setUp) already deducted 2 units under that name.
        original_item = InventoryItem.objects.get(store=self.store, name="Coke 1.5L")
        self.assertEqual(original_item.quantity_on_hand, Decimal("-2"))

        self.client.post(
            f"/transactions/{self.transaction.pk}/",
            self._post_data(quantity="2", unit_price="40.00", name="Coke 1.5L (corrected)"),
        )

        original_item.refresh_from_db()
        corrected_item = InventoryItem.objects.get(store=self.store, name="Coke 1.5L (corrected)")
        self.assertEqual(original_item.quantity_on_hand, Decimal("0"))
        self.assertEqual(corrected_item.quantity_on_hand, Decimal("-2"))

    def test_correcting_quantity_adjusts_the_existing_inventory_item(self):
        original_item = InventoryItem.objects.get(store=self.store, name="Coke 1.5L")
        self.assertEqual(original_item.quantity_on_hand, Decimal("-2"))

        self.client.post(
            f"/transactions/{self.transaction.pk}/",
            self._post_data(quantity="5", unit_price="40.00"),
        )

        original_item.refresh_from_db()
        self.assertEqual(original_item.quantity_on_hand, Decimal("-5"))

    def test_line_total_is_always_computed_from_quantity_times_unit_price(self):
        response = self.client.post(
            f"/transactions/{self.transaction.pk}/",
            self._post_data(quantity="3", unit_price="15.00"),
        )

        self.line_item.refresh_from_db()
        self.assertRedirects(response, f"/transactions/{self.transaction.pk}/")
        self.assertEqual(self.line_item.line_total, Decimal("45.00"))

    def test_correcting_line_item_name(self):
        response = self.client.post(
            f"/transactions/{self.transaction.pk}/",
            self._post_data(quantity="2", unit_price="40.00", name="Coke 1.5L (corrected)"),
        )

        self.line_item.refresh_from_db()
        self.assertRedirects(response, f"/transactions/{self.transaction.pk}/")
        self.assertEqual(self.line_item.name, "Coke 1.5L (corrected)")

    def test_rejects_blank_item_name(self):
        response = self.client.post(
            f"/transactions/{self.transaction.pk}/",
            self._post_data(quantity="2", unit_price="40.00", name="   "),
        )

        self.assertEqual(response.status_code, 200)
        self.line_item.refresh_from_db()
        self.assertEqual(self.line_item.name, "Coke 1.5L")

    def test_rejects_invalid_input_without_crashing(self):
        response = self.client.post(
            f"/transactions/{self.transaction.pk}/",
            self._post_data(quantity="not-a-number", unit_price="40.00"),
        )

        self.assertEqual(response.status_code, 200)
        self.transaction.refresh_from_db()
        self.line_item.refresh_from_db()
        self.assertTrue(self.transaction.needs_review)
        self.assertFalse(self.transaction.pending_approval)
        self.assertEqual(self.line_item.quantity, Decimal("2.00"))

    def test_correcting_the_transaction_date(self):
        original_time = self.transaction.recorded_at.timetz()

        response = self.client.post(
            f"/transactions/{self.transaction.pk}/",
            self._post_data(quantity="2", unit_price="40.00", recorded_at="2026-01-15"),
        )

        self.transaction.refresh_from_db()
        self.assertRedirects(response, f"/transactions/{self.transaction.pk}/")
        self.assertEqual(self.transaction.recorded_at.date().isoformat(), "2026-01-15")
        self.assertEqual(self.transaction.recorded_at.timetz(), original_time)

    def test_rejects_invalid_date_without_crashing(self):
        response = self.client.post(
            f"/transactions/{self.transaction.pk}/",
            self._post_data(quantity="2", unit_price="40.00", recorded_at="not-a-date"),
        )

        self.assertEqual(response.status_code, 200)
        self.transaction.refresh_from_db()
        self.assertTrue(self.transaction.needs_review)
        self.assertFalse(self.transaction.pending_approval)

    def test_editing_is_blocked_once_pending_approval(self):
        self.transaction.pending_approval = True
        self.transaction.save(update_fields=["pending_approval"])

        response = self.client.post(
            f"/transactions/{self.transaction.pk}/",
            self._post_data(quantity="999", unit_price="999"),
        )

        self.line_item.refresh_from_db()
        self.assertRedirects(response, f"/transactions/{self.transaction.pk}/")
        self.assertEqual(self.line_item.quantity, Decimal("2.00"))

    def test_editing_is_a_no_op_when_transaction_does_not_need_review(self):
        reconciled = save_receipt_extraction(
            store=self.store,
            extraction=_extraction(total_amount=Decimal("80.00")),
            receipt_image=None,
        )
        reconciled.needs_review = False
        reconciled.save(update_fields=["needs_review"])
        item = reconciled.line_items.get()

        response = self.client.post(
            f"/transactions/{reconciled.pk}/",
            {
                f"quantity_{item.pk}": "999",
                f"unit_price_{item.pk}": "999",
            },
        )

        item.refresh_from_db()
        self.assertRedirects(response, f"/transactions/{reconciled.pk}/")
        self.assertEqual(item.quantity, Decimal("2.00"))

    def test_other_users_transaction_is_not_editable(self):
        other_user = User.objects.create_user(username="other", password="testpass123")
        other_store = Store.objects.create(owner=other_user, name="Other Tindahan")
        other_transaction = save_receipt_extraction(
            store=other_store,
            extraction=_extraction(total_amount=Decimal("100.00")),
            receipt_image=None,
        )
        other_item = other_transaction.line_items.get()

        response = self.client.post(
            f"/transactions/{other_transaction.pk}/",
            {
                f"quantity_{other_item.pk}": "1",
                f"unit_price_{other_item.pk}": "1",
            },
        )

        self.assertEqual(response.status_code, 404)
        other_item.refresh_from_db()
        self.assertEqual(other_item.quantity, Decimal("2.00"))

    def test_requires_authentication(self):
        self.client.logout()

        response = self.client.get(f"/transactions/{self.transaction.pk}/")

        self.assertEqual(response.status_code, 302)


class TransactionDetailNavbarTests(TestCase):
    def test_store_is_in_context_so_the_navbar_can_show_its_name(self):
        user = User.objects.create_user(username="vendor", password="testpass123")
        store = Store.objects.create(owner=user, name="Test Tindahan")
        transaction = save_receipt_extraction(
            store=store,
            extraction=_extraction(total_amount=Decimal("80.00")),
            receipt_image=None,
        )
        self.client.force_login(user)

        response = self.client.get(f"/transactions/{transaction.pk}/")

        self.assertEqual(response.context["store"], store)
        self.assertContains(response, f'<a href="/stores/{store.pk}/" class="font-semibold text-lg" data-automation-id="nav-store-link">Test Tindahan</a>')


class TransactionApprovalTests(TestCase):
    def setUp(self):
        self.vendor = User.objects.create_user(username="vendor", password="testpass123")
        self.store = Store.objects.create(owner=self.vendor, name="Test Tindahan")
        self.staff = User.objects.create_user(username="staff", password="testpass123", is_staff=True)

        self.transaction = save_receipt_extraction(
            store=self.store,
            extraction=_extraction(total_amount=Decimal("100.00")),
            receipt_image=None,
        )
        self.transaction.pending_approval = True
        self.transaction.save(update_fields=["pending_approval"])

    def test_staff_can_approve(self):
        self.client.force_login(self.staff)

        response = self.client.post(f"/transactions/{self.transaction.pk}/approve/")

        self.transaction.refresh_from_db()
        self.assertRedirects(response, f"/transactions/{self.transaction.pk}/")
        self.assertFalse(self.transaction.needs_review)
        self.assertFalse(self.transaction.pending_approval)

    def test_staff_can_reject_sending_it_back_for_correction(self):
        self.client.force_login(self.staff)

        response = self.client.post(f"/transactions/{self.transaction.pk}/reject/")

        self.transaction.refresh_from_db()
        self.assertRedirects(response, f"/transactions/{self.transaction.pk}/")
        self.assertTrue(self.transaction.needs_review)
        self.assertFalse(self.transaction.pending_approval)

    def test_non_staff_cannot_approve(self):
        self.client.force_login(self.vendor)

        response = self.client.post(f"/transactions/{self.transaction.pk}/approve/")

        self.assertEqual(response.status_code, 403)
        self.transaction.refresh_from_db()
        self.assertTrue(self.transaction.pending_approval)

    def test_non_staff_cannot_reject(self):
        self.client.force_login(self.vendor)

        response = self.client.post(f"/transactions/{self.transaction.pk}/reject/")

        self.assertEqual(response.status_code, 403)

    def test_staff_can_view_another_users_transaction(self):
        self.client.force_login(self.staff)

        response = self.client.get(f"/transactions/{self.transaction.pk}/")

        self.assertEqual(response.status_code, 200)


class TransactionDeleteTests(TestCase):
    def setUp(self):
        self.vendor = User.objects.create_user(username="vendor", password="testpass123")
        self.store = Store.objects.create(owner=self.vendor, name="Test Tindahan")
        self.transaction = save_receipt_extraction(
            store=self.store,
            extraction=_extraction(total_amount=Decimal("80.00")),
            receipt_image=None,
        )

    def test_owner_can_delete_their_transaction(self):
        self.client.force_login(self.vendor)

        response = self.client.post(f"/transactions/{self.transaction.pk}/delete/")

        self.assertRedirects(response, f"/stores/{self.store.pk}/")
        self.transaction.refresh_from_db()
        self.assertIsNotNone(self.transaction.deleted_at)

    def test_staff_can_delete_another_users_transaction(self):
        staff = User.objects.create_user(username="staff", password="testpass123", is_staff=True)
        self.client.force_login(staff)

        response = self.client.post(f"/transactions/{self.transaction.pk}/delete/")

        self.assertRedirects(response, f"/stores/{self.store.pk}/")
        self.transaction.refresh_from_db()
        self.assertIsNotNone(self.transaction.deleted_at)

    def test_delete_records_the_timestamp(self):
        self.client.force_login(self.vendor)

        before = timezone.now()
        self.client.post(f"/transactions/{self.transaction.pk}/delete/")
        after = timezone.now()

        self.transaction.refresh_from_db()
        self.assertGreaterEqual(self.transaction.deleted_at, before)
        self.assertLessEqual(self.transaction.deleted_at, after)

    def test_other_users_cannot_delete_the_transaction(self):
        other_user = User.objects.create_user(username="other", password="testpass123")
        self.client.force_login(other_user)

        response = self.client.post(f"/transactions/{self.transaction.pk}/delete/")

        self.assertEqual(response.status_code, 404)
        self.transaction.refresh_from_db()
        self.assertIsNone(self.transaction.deleted_at)

    def test_requires_authentication(self):
        response = self.client.post(f"/transactions/{self.transaction.pk}/delete/")

        self.assertEqual(response.status_code, 302)
        self.transaction.refresh_from_db()
        self.assertIsNone(self.transaction.deleted_at)

    def test_deleted_transaction_stays_in_the_database(self):
        self.client.force_login(self.vendor)

        self.client.post(f"/transactions/{self.transaction.pk}/delete/")

        self.assertTrue(Transaction.objects.filter(pk=self.transaction.pk).exists())

    def test_deleted_transaction_is_hidden_from_the_dashboard(self):
        self.client.force_login(self.vendor)
        self.client.post(f"/transactions/{self.transaction.pk}/delete/")

        response = self.client.get(f"/stores/{self.store.pk}/")

        self.assertNotIn(self.transaction, response.context["transactions"])

    def test_deleted_transaction_detail_page_404s(self):
        self.client.force_login(self.vendor)
        self.client.post(f"/transactions/{self.transaction.pk}/delete/")

        response = self.client.get(f"/transactions/{self.transaction.pk}/")

        self.assertEqual(response.status_code, 404)

    def test_deleting_twice_404s_the_second_time(self):
        self.client.force_login(self.vendor)
        self.client.post(f"/transactions/{self.transaction.pk}/delete/")

        response = self.client.post(f"/transactions/{self.transaction.pk}/delete/")

        self.assertEqual(response.status_code, 404)


class DashboardViewTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="vendor", password="testpass123")
        self.store = Store.objects.create(owner=self.user, name="Test Tindahan")
        self.client.force_login(self.user)

    def test_dashboard_is_not_browser_cached(self):
        # Otherwise clicking "Back" after a correction shows a stale, pre-correction snapshot
        # (browser back-forward cache) instead of refetching current data from the server.
        response = self.client.get(f"/stores/{self.store.pk}/")

        self.assertIn("no-store", response.headers["Cache-Control"])

    def test_pending_approval_transactions_are_excluded_from_needs_review(self):
        flagged = save_receipt_extraction(
            store=self.store,
            extraction=_extraction(total_amount=Decimal("100.00")),
            receipt_image=None,
        )
        pending = save_receipt_extraction(
            store=self.store,
            extraction=_extraction(total_amount=Decimal("100.00")),
            receipt_image=None,
        )
        pending.pending_approval = True
        pending.save(update_fields=["pending_approval"])

        response = self.client.get(f"/stores/{self.store.pk}/")

        review_ids = [t.pk for t in response.context["review_transactions"]]
        self.assertEqual(review_ids, [flagged.pk])

    def test_pending_approvals_on_dashboard_are_scoped_to_this_store(self):
        staff = User.objects.create_user(username="staff", password="testpass123", is_staff=True)
        self.client.force_login(staff)

        other_store = Store.objects.create(owner=self.user, name="Other Branch")
        other_store_txn = save_receipt_extraction(
            store=other_store,
            extraction=_extraction(total_amount=Decimal("100.00")),
            receipt_image=None,
        )
        other_store_txn.pending_approval = True
        other_store_txn.save(update_fields=["pending_approval"])

        response = self.client.get(f"/stores/{self.store.pk}/")

        self.assertEqual(len(response.context["pending_approvals"]), 0)
        self.assertNotContains(response, "Other Branch")

    def test_recent_transactions_table_caps_at_five_with_view_all_link(self):
        for _ in range(6):
            save_receipt_extraction(
                store=self.store,
                extraction=_extraction(total_amount=Decimal("80.00")),
                receipt_image=None,
            )

        response = self.client.get(f"/stores/{self.store.pk}/")

        self.assertEqual(len(response.context["transactions"]), 6)
        self.assertContains(response, "View all")
        self.assertContains(response, f'href="/stores/{self.store.pk}/transactions/"')

    def test_no_view_all_link_when_five_or_fewer_transactions(self):
        for _ in range(5):
            save_receipt_extraction(
                store=self.store,
                extraction=_extraction(total_amount=Decimal("80.00")),
                receipt_image=None,
            )

        response = self.client.get(f"/stores/{self.store.pk}/")

        self.assertNotContains(response, "View all")


class ListViewsTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="vendor", password="testpass123")
        self.store = Store.objects.create(owner=self.user, name="Test Tindahan")
        self.client.force_login(self.user)

    def test_transaction_list_shows_more_than_five(self):
        for _ in range(7):
            save_receipt_extraction(
                store=self.store,
                extraction=_extraction(total_amount=Decimal("80.00")),
                receipt_image=None,
            )

        response = self.client.get(f"/stores/{self.store.pk}/transactions/")

        self.assertEqual(len(response.context["transactions"]), 7)

    def test_needs_review_list_shows_more_than_five(self):
        for _ in range(6):
            save_receipt_extraction(
                store=self.store,
                extraction=_extraction(total_amount=Decimal("100.00")),
                receipt_image=None,
            )

        response = self.client.get(f"/stores/{self.store.pk}/transactions/needs-review/")

        self.assertEqual(len(response.context["review_transactions"]), 6)

    def test_inventory_list_shows_more_than_five(self):
        for i in range(6):
            InventoryItem.objects.create(store=self.store, name=f"Item {i}")

        response = self.client.get(f"/stores/{self.store.pk}/inventory/")

        self.assertEqual(len(response.context["inventory_items"]), 6)

    def test_pending_approval_list_requires_staff(self):
        response = self.client.get(f"/stores/{self.store.pk}/transactions/pending-approval/")

        self.assertEqual(response.status_code, 403)

    def test_pending_approval_list_shows_more_than_five_for_staff(self):
        staff = User.objects.create_user(username="staff", password="testpass123", is_staff=True)
        self.client.force_login(staff)

        for _ in range(6):
            t = save_receipt_extraction(
                store=self.store,
                extraction=_extraction(total_amount=Decimal("100.00")),
                receipt_image=None,
            )
            t.pending_approval = True
            t.save(update_fields=["pending_approval"])

        response = self.client.get(f"/stores/{self.store.pk}/transactions/pending-approval/")

        self.assertEqual(len(response.context["pending_approvals"]), 6)

    def test_pending_approval_list_only_shows_this_stores_items(self):
        staff = User.objects.create_user(username="staff", password="testpass123", is_staff=True)
        self.client.force_login(staff)

        other_store = Store.objects.create(owner=self.user, name="Other Branch")
        this_store_txn = save_receipt_extraction(
            store=self.store,
            extraction=_extraction(total_amount=Decimal("100.00")),
            receipt_image=None,
        )
        this_store_txn.pending_approval = True
        this_store_txn.save(update_fields=["pending_approval"])

        other_store_txn = save_receipt_extraction(
            store=other_store,
            extraction=_extraction(total_amount=Decimal("100.00")),
            receipt_image=None,
        )
        other_store_txn.pending_approval = True
        other_store_txn.save(update_fields=["pending_approval"])

        response = self.client.get(f"/stores/{self.store.pk}/transactions/pending-approval/")

        pending_ids = [t.pk for t in response.context["pending_approvals"]]
        self.assertEqual(pending_ids, [this_store_txn.pk])


class MultiStoreTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="vendor", password="testpass123")
        self.client.force_login(self.user)

    def test_home_creates_and_lists_a_default_store_when_none_exist(self):
        response = self.client.get("/")

        store = Store.objects.get(owner=self.user)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Tindahan")
        self.assertContains(response, f'href="/stores/{store.pk}/"')

    def test_home_lists_the_single_store(self):
        store = Store.objects.create(owner=self.user, name="Solo Tindahan")

        response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Solo Tindahan")
        self.assertContains(response, f'href="/stores/{store.pk}/"')

    def test_home_shows_a_picker_when_the_user_has_multiple_stores(self):
        store_a = Store.objects.create(owner=self.user, name="Branch A")
        store_b = Store.objects.create(owner=self.user, name="Branch B")

        response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Branch A")
        self.assertContains(response, "Branch B")
        self.assertContains(response, f'href="/stores/{store_a.pk}/"')
        self.assertContains(response, f'href="/stores/{store_b.pk}/"')

    def test_can_create_a_new_store(self):
        Store.objects.create(owner=self.user, name="Existing Branch")

        response = self.client.post("/", {"name": "New Branch"})

        new_store = Store.objects.get(name="New Branch", owner=self.user)
        self.assertRedirects(response, f"/stores/{new_store.pk}/")

    def test_creating_a_store_with_a_blank_name_shows_an_error(self):
        response = self.client.post("/", {"name": "   "})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Store name is required.")
        self.assertFalse(Store.objects.filter(owner=self.user).exists())

    def test_a_user_cannot_view_another_users_store_dashboard(self):
        other_user = User.objects.create_user(username="other", password="testpass123")
        other_store = Store.objects.create(owner=other_user, name="Other Tindahan")

        response = self.client.get(f"/stores/{other_store.pk}/")

        self.assertEqual(response.status_code, 404)

    def test_staff_can_view_another_users_store_dashboard(self):
        other_user = User.objects.create_user(username="other", password="testpass123")
        other_store = Store.objects.create(owner=other_user, name="Other Tindahan")
        staff = User.objects.create_user(username="staff", password="testpass123", is_staff=True)
        self.client.force_login(staff)

        response = self.client.get(f"/stores/{other_store.pk}/")

        self.assertEqual(response.status_code, 200)


class ReceiptUploadSerializerTests(TestCase):
    def test_rejects_a_non_image_non_pdf_file(self):
        upload = SimpleUploadedFile("notes.txt", b"hello", content_type="text/plain")

        serializer = ReceiptUploadSerializer(data={"image": upload})

        self.assertFalse(serializer.is_valid())
        self.assertIn("image", serializer.errors)

    def test_accepts_a_pdf(self):
        upload = SimpleUploadedFile("receipt.pdf", b"%PDF-1.4 fake pdf bytes", content_type="application/pdf")

        serializer = ReceiptUploadSerializer(data={"image": upload})

        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_accepts_an_image(self):
        upload = SimpleUploadedFile("receipt.jpg", b"fake jpeg bytes", content_type="image/jpeg")

        serializer = ReceiptUploadSerializer(data={"image": upload})

        self.assertTrue(serializer.is_valid(), serializer.errors)


class TransactionReceiptIsPdfTests(TestCase):
    def setUp(self):
        user = User.objects.create_user(username="vendor", password="testpass123")
        self.store = Store.objects.create(owner=user, name="Test Tindahan")

    def test_true_for_a_pdf_filename(self):
        transaction = save_receipt_extraction(
            store=self.store,
            extraction=_extraction(total_amount=Decimal("80.00")),
            receipt_image=SimpleUploadedFile("receipt.pdf", b"%PDF-1.4", content_type="application/pdf"),
        )

        self.assertTrue(transaction.receipt_is_pdf)

    def test_false_for_an_image_filename(self):
        transaction = save_receipt_extraction(
            store=self.store,
            extraction=_extraction(total_amount=Decimal("80.00")),
            receipt_image=SimpleUploadedFile("receipt.jpg", b"fake", content_type="image/jpeg"),
        )

        self.assertFalse(transaction.receipt_is_pdf)

    def test_false_when_no_receipt_image(self):
        transaction = save_receipt_extraction(
            store=self.store,
            extraction=_extraction(total_amount=Decimal("80.00")),
            receipt_image=None,
        )

        self.assertFalse(transaction.receipt_is_pdf)
