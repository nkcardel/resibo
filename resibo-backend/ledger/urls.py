from django.urls import path

from ledger.views import ReceiptUploadView

urlpatterns = [
    path("receipts/upload/", ReceiptUploadView.as_view(), name="receipt-upload"),
]
