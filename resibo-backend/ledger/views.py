from rest_framework import status
from rest_framework.generics import ListAPIView
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from ledger.models import Transaction
from ledger.schemas import ReceiptExtraction
from ledger.serializers import ReceiptUploadSerializer, TransactionSerializer
from ledger.services.ledger import get_or_create_default_store, save_receipt_extraction
from ledger.services.receipt_extraction import extract_receipt


class ReceiptUploadView(APIView):
    """Upload a receipt photo, extract line items, and update the ledger."""

    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request):
        serializer = ReceiptUploadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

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
        )
