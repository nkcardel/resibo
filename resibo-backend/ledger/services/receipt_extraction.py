import base64
import json
from io import BytesIO

from anthropic import Anthropic
from django.conf import settings
from PIL import Image

from ledger.schemas import ReceiptExtraction

EXTRACTION_PROMPT = """You extract structured bookkeeping data from receipt photos for Filipino sari-sari stores and small vendors.

Return JSON only, matching this schema:
- transaction_type: "sale", "expense", or "restock"
- line_items: array of { name, quantity, unit_price }
- total_amount: number in PHP if visible, else null
- recorded_at: ISO 8601 datetime if visible on receipt, else null
- notes: optional string for payment method or unclear items

Rules:
- Prices are in Philippine pesos (PHP).
- Use plain product names (e.g. "Coke 1.5L", "Lucky Me Pancit Canton").
- If quantity is unclear, default quantity to 1.
- Prefer "sale" for customer purchases and "expense" for supplier/restock receipts unless clearly a restock delivery.
- Do not invent line items that are not on the receipt.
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
    if not settings.ANTHROPIC_API_KEY:
        raise RuntimeError("ANTHROPIC_API_KEY is not configured")

    encoded_image, media_type = _encode_image(image_file)
    client = Anthropic(api_key=settings.ANTHROPIC_API_KEY)

    response = client.messages.create(
        model=settings.RECEIPT_EXTRACTION_MODEL,
        max_tokens=1024,
        messages=[
            {
                "role": "user",
                "content": [
                    {
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": media_type,
                            "data": encoded_image,
                        },
                    },
                    {"type": "text", "text": EXTRACTION_PROMPT},
                ],
            }
        ],
    )

    raw_text = "".join(
        block.text for block in response.content if block.type == "text"
    ).strip()

    if raw_text.startswith("```"):
        raw_text = raw_text.strip("`")
        if raw_text.startswith("json"):
            raw_text = raw_text[4:].strip()

    payload = json.loads(raw_text)
    return ReceiptExtraction.model_validate(payload)
