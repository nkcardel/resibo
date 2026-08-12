import os
from decimal import Decimal

# Playwright's sync API leaks asyncio's private "current running loop" marker onto
# whichever thread calls it (playwright/_impl/_sync_base.py sets it via
# asyncio._set_running_loop and never clears it), which makes Django's async-safety
# check see a false positive "running event loop" on the main test thread and raise
# SynchronousOnlyOperation on the next ORM call. Nothing is actually running
# concurrently against the DB here — this must be set before Django's DB layer is
# imported/used.
os.environ.setdefault("DJANGO_ALLOW_ASYNC_UNSAFE", "1")

from django.contrib.auth import get_user_model
from django.test import LiveServerTestCase
from playwright.sync_api import sync_playwright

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


class BrowserTestCase(LiveServerTestCase):
    """Drives the real app in headless Chromium, for behavior that only exists client-side (JS row clicks, history.back())."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()
        super().tearDownClass()

    def setUp(self):
        super().setUp()
        self.page = self.browser.new_page()

    def tearDown(self):
        self.page.close()
        super().tearDown()

    def goto(self, path):
        self.page.goto(f"{self.live_server_url}{path}", wait_until="domcontentloaded")

    def login(self, username, password):
        self.goto("/accounts/login/")
        self.page.fill('input[name="username"]', username)
        self.page.fill('input[name="password"]', password)
        self.page.click('button[type="submit"]')
        self.page.wait_for_load_state("domcontentloaded")


class StoreNavigationE2ETests(BrowserTestCase):
    def setUp(self):
        super().setUp()
        self.user = User.objects.create_user(username="vendor", password="testpass123")

    def test_login_lands_on_the_store_picker_for_a_multi_store_owner(self):
        Store.objects.create(owner=self.user, name="Branch A")
        Store.objects.create(owner=self.user, name="Branch B")

        self.login("vendor", "testpass123")

        self.page.wait_for_selector("text=Add a new store")
        assert self.page.get_by_role("link", name="Branch A").is_visible()
        assert self.page.get_by_role("link", name="Branch B").is_visible()

    def test_clicking_a_store_opens_its_dashboard(self):
        store = Store.objects.create(owner=self.user, name="Branch A")
        Store.objects.create(owner=self.user, name="Branch B")
        self.login("vendor", "testpass123")
        self.page.wait_for_selector("text=Add a new store")

        self.page.get_by_role("link", name="Branch A").click()
        self.page.wait_for_load_state("domcontentloaded")

        assert self.page.url.rstrip("/").endswith(f"/stores/{store.pk}")
        self.page.wait_for_selector("text=Recent transactions")

    def test_clicking_a_transaction_row_navigates_to_its_detail_page(self):
        store = Store.objects.create(owner=self.user, name="Branch A")
        transaction = save_receipt_extraction(
            store=store,
            extraction=_extraction(total_amount=Decimal("80.00")),
            receipt_image=None,
        )
        self.login("vendor", "testpass123")
        self.goto(f"/stores/{store.pk}/transactions/")

        # Click on the payment-method cell text, which has no <a> of its own —
        # only the base.html row-click JS listener can make this navigate.
        self.page.click(f"text={transaction.get_payment_method_display()}")
        self.page.wait_for_load_state("domcontentloaded")

        assert self.page.url.rstrip("/").endswith(f"/transactions/{transaction.pk}")


class BackButtonHistoryE2ETests(BrowserTestCase):
    """The back links use history.back() with an href fallback — only a real browser can prove this works."""

    def setUp(self):
        super().setUp()
        self.user = User.objects.create_user(username="vendor", password="testpass123")
        self.store = Store.objects.create(owner=self.user, name="Branch A")
        self.transaction = save_receipt_extraction(
            store=self.store,
            extraction=_extraction(total_amount=Decimal("80.00")),
            receipt_image=None,
        )

    def test_back_from_detail_returns_to_wherever_you_came_from(self):
        self.login("vendor", "testpass123")

        # Build a real 3-page navigation chain: dashboard -> transactions list -> detail.
        self.goto(f"/stores/{self.store.pk}/")
        self.goto(f"/stores/{self.store.pk}/transactions/")
        self.page.click(f"text={self.transaction.get_payment_method_display()}")
        self.page.wait_for_load_state("domcontentloaded")
        assert self.page.url.rstrip("/").endswith(f"/transactions/{self.transaction.pk}")

        # First "Back" must return to the transactions list (where we actually came from),
        # not jump straight to the dashboard.
        self.page.click("text=Back")
        self.page.wait_for_load_state("domcontentloaded")
        assert self.page.url.rstrip("/").endswith(f"/stores/{self.store.pk}/transactions"), self.page.url

        # Second "Back" continues up the same chain to the dashboard.
        self.page.click("text=Back")
        self.page.wait_for_load_state("domcontentloaded")
        assert self.page.url.rstrip("/").endswith(f"/stores/{self.store.pk}"), self.page.url

    def test_single_back_click_leaves_the_page_after_saving_a_correction(self):
        # A plain form POST-redirect-GET back to the same URL used to push a second,
        # identical-looking history entry — requiring two "Back" clicks to actually leave.
        self.login("vendor", "testpass123")
        self.goto(f"/stores/{self.store.pk}/")
        self.goto(f"/transactions/{self.transaction.pk}/")
        self.page.wait_for_selector("text=Needs review")

        self.page.fill(f'input[name="quantity_{self.transaction.line_items.get().pk}"]', "3")
        self.page.click('button:has-text("Save corrections")')
        self.page.wait_for_selector("text=Pending approval")

        self.page.click("text=Back")
        self.page.wait_for_load_state("domcontentloaded")
        assert self.page.url.rstrip("/").endswith(f"/stores/{self.store.pk}"), self.page.url


class ReviewAndApprovalE2ETests(BrowserTestCase):
    def setUp(self):
        super().setUp()
        self.vendor = User.objects.create_user(username="vendor", password="testpass123")
        self.staff = User.objects.create_user(username="staff", password="testpass123", is_staff=True)
        self.store = Store.objects.create(owner=self.vendor, name="Branch A")
        self.transaction = save_receipt_extraction(
            store=self.store,
            extraction=_extraction(total_amount=Decimal("100.00")),
            receipt_image=None,
        )
        self.line_item = self.transaction.line_items.get()

    def test_correcting_line_items_then_staff_approving_through_the_ui(self):
        self.login("vendor", "testpass123")
        self.goto(f"/transactions/{self.transaction.pk}/")
        self.page.wait_for_selector("text=Needs review")

        self.page.fill(f'input[name="quantity_{self.line_item.pk}"]', "2.5")
        self.page.fill(f'input[name="unit_price_{self.line_item.pk}"]', "40.00")
        self.page.wait_for_selector(f"#line-total-{self.line_item.pk}:has-text('100.00')")

        self.page.fill('input[name="recorded_at"]', "2026-01-15")
        self.page.wait_for_selector("#header-date:has-text('Jan 15, 2026')")

        self.page.click('button:has-text("Save corrections")')
        self.page.wait_for_load_state("domcontentloaded")

        self.page.wait_for_selector("text=Pending approval")
        self.transaction.refresh_from_db()
        assert self.transaction.pending_approval is True
        assert self.transaction.recorded_at.date().isoformat() == "2026-01-15"

        self.page.click('button[type="submit"]:has-text("Log out")')
        self.page.wait_for_load_state("domcontentloaded")
        self.login("staff", "testpass123")
        self.goto(f"/transactions/{self.transaction.pk}/")

        self.page.click('button:has-text("Approve")')
        self.page.wait_for_load_state("domcontentloaded")

        self.page.wait_for_selector("text=Verified")
        self.transaction.refresh_from_db()
        assert self.transaction.needs_review is False
        assert self.transaction.pending_approval is False
