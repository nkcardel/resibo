from django.urls import path

from ledger.views import ReceiptUploadView, TransactionsNeedingReviewView

urlpatterns = [
    path("receipts/upload/", ReceiptUploadView.as_view(), name="receipt-upload"),
    path(
        "transactions/needs-review/",
        TransactionsNeedingReviewView.as_view(),
        name="transactions-needs-review",
    ),
]
