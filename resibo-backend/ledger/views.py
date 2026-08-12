from datetime import datetime
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.cache import never_cache
from django.views.generic import DetailView, TemplateView
from rest_framework import status
from rest_framework.generics import ListAPIView
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from ledger.models import InventoryItem, Store, Transaction
from ledger.schemas import ReceiptExtraction
from ledger.serializers import ReceiptUploadSerializer, TransactionSerializer, validate_receipt_file
from ledger.services.ledger import (
    apply_line_item_corrections,
    get_or_create_default_store,
    save_receipt_extraction,
)
from ledger.services.receipt_extraction import extract_receipt


def _extract_and_save(request, store, image):
    try:
        extraction = extract_receipt(image)
    except RuntimeError as exc:
        messages.error(request, str(exc))
        return None
    except Exception as exc:
        messages.error(request, f"Receipt extraction failed: {exc}")
        return None
    finally:
        image.seek(0)

    return save_receipt_extraction(
        store=store,
        extraction=extraction,
        receipt_image=image,
        extraction_raw=extraction.model_dump(mode="json"),
    )


def _get_accessible_store(request, store_id):
    """A store's owner can always access it; staff can access any store (needed to review corrections)."""
    queryset = Store.objects.all() if request.user.is_staff else Store.objects.filter(owner=request.user)
    return get_object_or_404(queryset, pk=store_id)


class ReceiptUploadView(APIView):
    """Upload a receipt photo, extract line items, and update the ledger."""

    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request):
        serializer = ReceiptUploadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        store_id = serializer.validated_data.get("store_id")
        if store_id:
            store = get_object_or_404(Store, pk=store_id, owner=request.user)
        else:
            store = get_or_create_default_store(request.user)

        store_name = serializer.validated_data.get("store_name", "").strip()
        if store_name:
            store.name = store_name
            store.save(update_fields=["name"])

        image = serializer.validated_data["image"]

        try:
            extraction = extract_receipt(image)
        except RuntimeError as exc:
            return Response(
                {"detail": str(exc)},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        except Exception as exc:
            return Response(
                {"detail": f"Receipt extraction failed: {exc}"},
                status=status.HTTP_422_UNPROCESSABLE_ENTITY,
            )
        finally:
            image.seek(0)

        ledger_transaction = save_receipt_extraction(
            store=store,
            extraction=extraction,
            receipt_image=image,
            extraction_raw=extraction.model_dump(mode="json"),
        )

        return Response(
            {
                "extraction": ReceiptExtraction.model_validate(extraction).model_dump(
                    mode="json"
                ),
                "transaction": TransactionSerializer(ledger_transaction).data,
            },
            status=status.HTTP_201_CREATED,
        )


class TransactionsNeedingReviewView(ListAPIView):
    """List transactions flagged because line items didn't reconcile with the receipt total."""

    serializer_class = TransactionSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return Transaction.objects.filter(
            store__owner=self.request.user,
            needs_review=True,
            deleted_at__isnull=True,
        )


class StoreListView(LoginRequiredMixin, View):
    """Landing page listing all of the user's stores; clicking one opens its dashboard."""

    def get(self, request):
        stores = list(Store.objects.filter(owner=request.user).order_by("name"))
        if not stores:
            stores = [get_or_create_default_store(request.user)]
        return render(request, "store_list.html", {"stores": stores})

    def post(self, request):
        name = request.POST.get("name", "").strip()
        if name:
            store = Store.objects.create(owner=request.user, name=name)
            return redirect("store-dashboard", store_id=store.pk)
        stores = list(Store.objects.filter(owner=request.user).order_by("name"))
        return render(
            request,
            "store_list.html",
            {"stores": stores, "error": "Store name is required."},
        )


@method_decorator(never_cache, name="dispatch")
class StoreDashboardView(LoginRequiredMixin, TemplateView):
    template_name = "dashboard.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        store = _get_accessible_store(self.request, self.kwargs["store_id"])
        transactions = Transaction.objects.filter(store=store, deleted_at__isnull=True)
        context["store"] = store
        context["is_owner"] = store.owner_id == self.request.user.id
        context["transactions"] = transactions
        context["review_transactions"] = transactions.filter(
            needs_review=True, pending_approval=False
        )
        context["inventory_items"] = InventoryItem.objects.filter(store=store)
        if self.request.user.is_staff:
            context["pending_approvals"] = transactions.filter(pending_approval=True)
        return context


class ReceiptUploadPageView(LoginRequiredMixin, View):
    """Web form counterpart to the API's ReceiptUploadView, for uploading a receipt photo from the dashboard."""

    def post(self, request, store_id):
        store = _get_accessible_store(request, store_id)
        image = request.FILES.get("image")
        if not image:
            messages.error(request, "Choose a receipt photo to upload.")
            return redirect("store-dashboard", store_id=store.pk)

        try:
            validate_receipt_file(image)
        except ValidationError as exc:
            messages.error(request, exc.message)
            return redirect("store-dashboard", store_id=store.pk)

        ledger_transaction = _extract_and_save(request, store, image)
        if ledger_transaction is not None:
            messages.success(request, "Receipt successfully uploaded. It's now flagged for review.")

        return redirect("store-dashboard", store_id=store.pk)


@method_decorator(never_cache, name="dispatch")
class TransactionListView(LoginRequiredMixin, TemplateView):
    template_name = "transactions_list.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        store = _get_accessible_store(self.request, self.kwargs["store_id"])
        context["store"] = store
        context["transactions"] = Transaction.objects.filter(store=store, deleted_at__isnull=True)
        return context


@method_decorator(never_cache, name="dispatch")
class NeedsReviewListView(LoginRequiredMixin, TemplateView):
    template_name = "needs_review_list.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        store = _get_accessible_store(self.request, self.kwargs["store_id"])
        context["store"] = store
        context["review_transactions"] = Transaction.objects.filter(
            store=store, needs_review=True, pending_approval=False, deleted_at__isnull=True
        )
        return context


@method_decorator(never_cache, name="dispatch")
class PendingApprovalListView(LoginRequiredMixin, UserPassesTestMixin, TemplateView):
    template_name = "pending_approval_list.html"
    raise_exception = True

    def test_func(self):
        return self.request.user.is_staff

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        store = _get_accessible_store(self.request, self.kwargs["store_id"])
        context["store"] = store
        context["pending_approvals"] = Transaction.objects.filter(
            store=store, pending_approval=True, deleted_at__isnull=True
        )
        return context


@method_decorator(never_cache, name="dispatch")
class InventoryListView(LoginRequiredMixin, TemplateView):
    template_name = "inventory_list.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        store = _get_accessible_store(self.request, self.kwargs["store_id"])
        context["store"] = store
        context["inventory_items"] = InventoryItem.objects.filter(store=store)
        return context


@method_decorator(never_cache, name="dispatch")
class TransactionDetailView(LoginRequiredMixin, DetailView):
    template_name = "transaction_detail.html"
    context_object_name = "transaction"

    def get_object(self):
        queryset = Transaction.objects.filter(deleted_at__isnull=True).prefetch_related("line_items")
        if not self.request.user.is_staff:
            queryset = queryset.filter(store__owner=self.request.user)
        return get_object_or_404(queryset, pk=self.kwargs["pk"])

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["store"] = self.object.store
        return context

    def post(self, request, *args, **kwargs):
        transaction = self.object = get_object_or_404(
            Transaction.objects.prefetch_related("line_items"),
            pk=self.kwargs["pk"],
            store__owner=self.request.user,
            deleted_at__isnull=True,
        )

        if not transaction.needs_review or transaction.pending_approval:
            return redirect("transaction-detail", pk=transaction.pk)

        corrections = {}
        try:
            new_date = datetime.strptime(request.POST["recorded_at"], "%Y-%m-%d").date()
            recorded_at = datetime.combine(new_date, transaction.recorded_at.timetz())

            for item in transaction.line_items.all():
                name = request.POST[f"name_{item.pk}"].strip()
                if not name:
                    raise ValueError("Item name cannot be blank.")
                corrections[item.pk] = {
                    "name": name,
                    "quantity": Decimal(request.POST[f"quantity_{item.pk}"]),
                    "unit_price": Decimal(request.POST[f"unit_price_{item.pk}"]),
                }
        except (KeyError, InvalidOperation, ValueError):
            context = self.get_context_data(object=transaction)
            context["error"] = "Enter a valid date, an item name, and valid numbers for quantity and unit price."
            return self.render_to_response(context)

        apply_line_item_corrections(ledger_transaction=transaction, corrections=corrections, recorded_at=recorded_at)

        return redirect("transaction-detail", pk=transaction.pk)


class TransactionDeleteView(LoginRequiredMixin, View):
    def post(self, request, pk):
        queryset = Transaction.objects.filter(deleted_at__isnull=True)
        if not request.user.is_staff:
            queryset = queryset.filter(store__owner=request.user)
        transaction = get_object_or_404(queryset, pk=pk)
        transaction.deleted_at = timezone.now()
        transaction.save(update_fields=["deleted_at"])
        messages.success(request, "Transaction deleted.")
        return redirect("store-dashboard", store_id=transaction.store_id)


class TransactionApproveView(LoginRequiredMixin, UserPassesTestMixin, View):
    raise_exception = True

    def test_func(self):
        return self.request.user.is_staff

    def post(self, request, pk):
        transaction = get_object_or_404(Transaction, pk=pk, pending_approval=True, deleted_at__isnull=True)
        transaction.needs_review = False
        transaction.pending_approval = False
        transaction.save(update_fields=["needs_review", "pending_approval"])
        return redirect("transaction-detail", pk=pk)


class TransactionRejectView(LoginRequiredMixin, UserPassesTestMixin, View):
    raise_exception = True

    def test_func(self):
        return self.request.user.is_staff

    def post(self, request, pk):
        transaction = get_object_or_404(Transaction, pk=pk, pending_approval=True, deleted_at__isnull=True)
        transaction.pending_approval = False
        transaction.save(update_fields=["pending_approval"])
        return redirect("transaction-detail", pk=pk)
