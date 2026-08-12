import base64
import json
import time
from io import BytesIO

import pymupdf
from django.conf import settings
from openai import (
    APIConnectionError,
    APITimeoutError,
    InternalServerError,
    OpenAI,
    RateLimitError,
)
from pydantic import ValidationError
from PIL import Image, ImageOps

from ledger.schemas import ReceiptExtraction

EXTRACTION_PROMPT = """You extract structured bookkeeping data from receipt photos for Filipino sari-sari stores and small vendors.

Return JSON only, matching this schema:
- transaction_type: "sale", "expense", or "restock"
- payment_method: "cash", "card", "ewallet", "qr_ph", or "bank_transfer"
- invoice_number: the invoice / sales invoice number printed on the receipt (e.g. next to "Invoice No.", "SI No.", "OR No."), else null
- line_items: array of { name, quantity, unit_price }
- total_amount: number in PHP if visible, else null
- recorded_at: ISO 8601 datetime if visible on receipt, else null
- notes: optional string for unclear items or other context

Rules:
- Prices are in Philippine pesos (PHP).
- Use plain product names (e.g. "Coke 1.5L", "Lucky Me Pancit Canton").
- If quantity is unclear, default quantity to 1.
- Prefer "sale" for customer purchases and "expense" for supplier/restock receipts unless clearly a restock delivery.
- Do not invent line items that are not on the receipt.
- For payment_method: "card" for debit/credit card slips, "ewallet" for GCash/Maya/other e-wallet references, "qr_ph" if "QR Ph" or a QR code payment is mentioned, "bank_transfer" for bank references, otherwise default to "cash".
- Transcribe numbers and names literally, exactly as printed or written. Do not "clean up" or guess at illegible text — if a specific character is genuinely ambiguous (e.g. handwritten 0/O, 1/l/I, 5/S, 6/8), pick the reading most consistent with the rest of the receipt's math; if you still cannot tell, note the uncertainty in `notes` instead of silently guessing.
- Many receipts are handwritten with a per-line Amount/Total column in addition to Unit Price. A line's Amount should equal Quantity × Unit Price. If your read of Unit Price is inconsistent with the Amount column for that line, trust whichever number is more clearly written and correct the other one (e.g. recompute unit_price as amount / quantity when the Amount digits are clearer).
- Before responding, verify that each line item's quantity × unit_price sums to total_amount. If it doesn't, re-read the unclear handwritten quantities/prices rather than the printed total, and correct them.
- You may be given multiple images that are consecutive pages of the same receipt — combine them into one extraction as if it were a single continuous document, the same way you'd handle a receipt printed on both sides of a page.
"""

# Kept in sync by hand with ledger.schemas.ReceiptExtraction. OpenAI's strict
# structured-outputs mode only supports plain JSON Schema types (no Decimal,
# no field defaults, every property required), so it can't be generated from
# the Pydantic model directly.
RESPONSE_JSON_SCHEMA = {
    "name": "receipt_extraction",
    "strict": True,
    "schema": {
        "type": "object",
        "properties": {
            "transaction_type": {
                "type": "string",
                "enum": ["sale", "expense", "restock"],
            },
            "payment_method": {
                "type": "string",
                "enum": ["cash", "card", "ewallet", "qr_ph", "bank_transfer"],
            },
            "invoice_number": {"type": ["string", "null"]},
            "line_items": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string"},
                        "quantity": {"type": "number"},
                        "unit_price": {"type": "number"},
                    },
                    "required": ["name", "quantity", "unit_price"],
                    "additionalProperties": False,
                },
            },
            "total_amount": {"type": ["number", "null"]},
            "recorded_at": {
                "type": ["string", "null"],
                "description": "ISO 8601 datetime if visible on the receipt, else null",
            },
            "notes": {"type": ["string", "null"]},
        },
        "required": [
            "transaction_type",
            "payment_method",
            "invoice_number",
            "line_items",
            "total_amount",
            "recorded_at",
            "notes",
        ],
        "additionalProperties": False,
    },
}

_MAX_DIMENSION = 2048
_JPEG_QUALITY = 90
_MAX_PDF_PAGES = 20  # a single receipt spanning more pages than this is implausible
_MAX_ATTEMPTS = 2
_RETRY_BACKOFF_SECONDS = 1
_RETRYABLE_API_ERRORS = (
    RateLimitError,
    APIConnectionError,
    APITimeoutError,
    InternalServerError,
)


def _encode_pil_image(image: Image.Image) -> tuple[str, str]:
    image_format = (image.format or "JPEG").upper()
    if image_format not in {"JPEG", "PNG", "WEBP", "GIF"}:
        image_format = "JPEG"

    image = ImageOps.exif_transpose(image)
    image.thumbnail((_MAX_DIMENSION, _MAX_DIMENSION), Image.LANCZOS)

    save_kwargs = {"format": image_format}
    if image_format == "JPEG":
        save_kwargs["quality"] = _JPEG_QUALITY
        if image.mode != "RGB":
            image = image.convert("RGB")

    buffer = BytesIO()
    image.save(buffer, **save_kwargs)
    encoded = base64.standard_b64encode(buffer.getvalue()).decode("ascii")
    media_type = f"image/{image_format.lower()}"
    return encoded, media_type


def _pdf_pages_to_images(data: bytes) -> list[Image.Image]:
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        if doc.page_count > _MAX_PDF_PAGES:
            raise ValueError(
                f"This PDF has {doc.page_count} pages, too many for a single receipt. "
                "Make sure it contains just one receipt, and split it if it doesn't."
            )
        return [Image.open(BytesIO(page.get_pixmap(dpi=200).tobytes("png"))) for page in doc]


def _prepare_image_parts(image_file) -> list[dict]:
    raw = image_file.read()
    image_file.seek(0)

    if raw[:5] == b"%PDF-":
        images = _pdf_pages_to_images(raw)
    else:
        images = [Image.open(BytesIO(raw))]

    parts = []
    for image in images:
        encoded, media_type = _encode_pil_image(image)
        parts.append(
            {
                "type": "image_url",
                "image_url": {
                    "url": f"data:{media_type};base64,{encoded}",
                    "detail": "high",
                },
            }
        )
    return parts


def _parse_response(content: str) -> str:
    raw_text = content.strip()
    if raw_text.startswith("```"):
        raw_text = raw_text.strip("`")
        if raw_text.startswith("json"):
            raw_text = raw_text[4:].strip()
    return raw_text


def extract_receipt(image_file) -> ReceiptExtraction:
    if not settings.OPENAI_API_KEY:
        raise RuntimeError("OPENAI_API_KEY is not configured")

    image_parts = _prepare_image_parts(image_file)
    client = OpenAI(api_key=settings.OPENAI_API_KEY)

    messages = [
        {
            "role": "user",
            "content": [{"type": "text", "text": EXTRACTION_PROMPT}, *image_parts],
        }
    ]

    last_error: Exception | None = None
    for attempt in range(_MAX_ATTEMPTS):
        try:
            response = client.chat.completions.create(
                model=settings.RECEIPT_EXTRACTION_MODEL,
                max_tokens=2048,
                temperature=0,
                response_format={
                    "type": "json_schema",
                    "json_schema": RESPONSE_JSON_SCHEMA,
                },
                messages=messages,
            )
        except _RETRYABLE_API_ERRORS as exc:
            last_error = exc
            if attempt < _MAX_ATTEMPTS - 1:
                time.sleep(_RETRY_BACKOFF_SECONDS)
                continue
            raise

        raw_text = _parse_response(response.choices[0].message.content)

        try:
            payload = json.loads(raw_text)
            return ReceiptExtraction.model_validate(payload)
        except (json.JSONDecodeError, ValidationError) as exc:
            last_error = exc
            if attempt < _MAX_ATTEMPTS - 1:
                messages.append({"role": "assistant", "content": raw_text})
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            "That response was invalid: "
                            f"{exc}. Resend corrected JSON matching the schema exactly."
                        ),
                    }
                )
                continue
            raise

    raise last_error
