import io

import pymupdf
from django.test import SimpleTestCase
from PIL import Image

from ledger.services.receipt_extraction import (
    _MAX_PDF_PAGES,
    _pdf_pages_to_images,
    _prepare_image_parts,
)


def _make_pdf_bytes(num_pages: int) -> bytes:
    doc = pymupdf.open()
    for _ in range(num_pages):
        doc.new_page()
    data = doc.tobytes()
    doc.close()
    return data


def _make_png_bytes() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (10, 10), color="white").save(buffer, format="PNG")
    return buffer.getvalue()


class PrepareImagePartsTests(SimpleTestCase):
    def test_plain_image_produces_a_single_image_part(self):
        parts = _prepare_image_parts(io.BytesIO(_make_png_bytes()))

        self.assertEqual(len(parts), 1)
        self.assertEqual(parts[0]["type"], "image_url")
        self.assertTrue(parts[0]["image_url"]["url"].startswith("data:image/"))
        self.assertEqual(parts[0]["image_url"]["detail"], "high")

    def test_single_page_pdf_produces_a_single_image_part(self):
        parts = _prepare_image_parts(io.BytesIO(_make_pdf_bytes(1)))

        self.assertEqual(len(parts), 1)
        self.assertTrue(parts[0]["image_url"]["url"].startswith("data:image/"))

    def test_multi_page_pdf_produces_one_image_part_per_page_in_order(self):
        parts = _prepare_image_parts(io.BytesIO(_make_pdf_bytes(3)))

        self.assertEqual(len(parts), 3)

    def test_reads_the_underlying_file_without_consuming_it(self):
        image_file = io.BytesIO(_make_png_bytes())

        _prepare_image_parts(image_file)

        self.assertEqual(image_file.tell(), 0)


class PdfPagesToImagesTests(SimpleTestCase):
    def test_pdf_with_too_many_pages_is_rejected(self):
        with self.assertRaises(ValueError):
            _pdf_pages_to_images(_make_pdf_bytes(_MAX_PDF_PAGES + 1))

    def test_pdf_at_the_page_limit_is_allowed(self):
        images = _pdf_pages_to_images(_make_pdf_bytes(_MAX_PDF_PAGES))

        self.assertEqual(len(images), _MAX_PDF_PAGES)
