import base64
import json
from io import BytesIO

from django.conf import settings
from openai import OpenAI
from PIL import Image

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
- Before responding, verify that each line item's quantity × unit_price sums to total_amount. If it doesn't, re-read the unclear handwritten quantities/prices rather than the printed total, and correct them.
"""


def _encode_image(image_file) -> tuple[str, str]:
    image = Image.open(image_file)
    image_format = (image.format or "JPEG").upper()
    if image_format not in {"JPEG", "PNG", "WEBP", "GIF"}:
        image_format = "JPEG"

    buffer = BytesIO()
    image.save(buffer, format=image_format)
    encoded = base64.standard_b64encode(buffer.getvalue()).decode("ascii")
    media_type = f"image/{image_format.lower()}"
    return encoded, media_type


def extract_receipt(image_file) -> ReceiptExtraction:
    if not settings.OPENAI_API_KEY:
        raise RuntimeError("OPENAI_API_KEY is not configured")

    encoded_image, media_type = _encode_image(image_file)
    client = OpenAI(api_key=settings.OPENAI_API_KEY)

    response = client.chat.completions.create(
        model=settings.RECEIPT_EXTRACTION_MODEL,
        max_tokens=1024,
        response_format={"type": "json_object"},
        messages=[
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": EXTRACTION_PROMPT},
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": f"data:{media_type};base64,{encoded_image}"
                        },
                    },
                ],
            }
        ],
    )

    raw_text = response.choices[0].message.content.strip()

    if raw_text.startswith("```"):
        raw_text = raw_text.strip("`")
        if raw_text.startswith("json"):
            raw_text = raw_text[4:].strip()

    payload = json.loads(raw_text)
    return ReceiptExtraction.model_validate(payload)
