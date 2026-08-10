from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path

from ledger.views import (
    InventoryListView,
    NeedsReviewListView,
    PendingApprovalListView,
    ReceiptUploadPageView,
    StoreDashboardView,
    StoreListView,
    TransactionApproveView,
    TransactionDeleteView,
    TransactionDetailView,
    TransactionListView,
    TransactionRejectView,
)

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/", include("ledger.urls")),
    path("accounts/", include("django.contrib.auth.urls")),
    path("", StoreListView.as_view(), name="dashboard"),
    path("stores/<int:store_id>/", StoreDashboardView.as_view(), name="store-dashboard"),
    path("stores/<int:store_id>/upload/", ReceiptUploadPageView.as_view(), name="receipt-upload"),
    path("stores/<int:store_id>/transactions/", TransactionListView.as_view(), name="transaction-list"),
    path(
        "stores/<int:store_id>/transactions/needs-review/",
        NeedsReviewListView.as_view(),
        name="needs-review-list",
    ),
    path("stores/<int:store_id>/inventory/", InventoryListView.as_view(), name="inventory-list"),
    path(
        "stores/<int:store_id>/transactions/pending-approval/",
        PendingApprovalListView.as_view(),
        name="pending-approval-list",
    ),
    path("transactions/<int:pk>/", TransactionDetailView.as_view(), name="transaction-detail"),
    path("transactions/<int:pk>/delete/", TransactionDeleteView.as_view(), name="transaction-delete"),
    path("transactions/<int:pk>/approve/", TransactionApproveView.as_view(), name="transaction-approve"),
    path("transactions/<int:pk>/reject/", TransactionRejectView.as_view(), name="transaction-reject"),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
