"""Optional visual math OCR. Results are proposals and never replace native PDF text."""
from functools import lru_cache
from io import BytesIO

import pymupdf


class MathOCRError(Exception):
    """Raised when visual math OCR cannot process a page."""


@lru_cache(maxsize=1)
def _get_pix2text():
    try:
        from pix2text import Pix2Text
    except ImportError as exc:
        raise MathOCRError(
            "Math OCR is not installed. Install backend/requirements-ocr.txt."
        ) from exc

    try:
        return Pix2Text.from_config(device="cpu")
    except Exception as exc:
        raise MathOCRError(
            "Could not initialize Pix2Text. Check model download and OCR dependencies."
        ) from exc


def _serialise_position(position) -> list[list[float]]:
    try:
        return [[float(value) for value in point] for point in position]
    except (TypeError, ValueError):
        return []


def recognize_page_math(pdf_content: bytes, page_number: int) -> dict:
    """Render one 1-based PDF page and return structured OCR proposals."""
    try:
        pdf = pymupdf.open(stream=pdf_content, filetype="pdf")
    except (pymupdf.FileDataError, RuntimeError, ValueError) as exc:
        raise MathOCRError("The stored file is not a readable PDF.") from exc

    try:
        if pdf.needs_pass:
            raise MathOCRError("Password-protected PDFs cannot be processed.")
        if page_number < 1 or page_number > pdf.page_count:
            raise MathOCRError("Page number is outside the document.")
        page = pdf.load_page(page_number - 1)
        # 2x scale gives the recognizer more pixels for small subscripts.
        pixmap = page.get_pixmap(matrix=pymupdf.Matrix(2, 2), alpha=False)
        image_bytes = pixmap.tobytes("png")
    finally:
        pdf.close()

    try:
        from PIL import Image
        image = Image.open(BytesIO(image_bytes)).convert("RGB")
        blocks = _get_pix2text().recognize_text_formula(
            image,
            return_text=False,
            resized_shape=1200,
        )
    except MathOCRError:
        raise
    except Exception as exc:
        raise MathOCRError("Visual OCR failed while recognizing this page.") from exc

    results = []
    for block in blocks or []:
        text = str(block.get("text", "")).strip()
        if not text:
            continue
        try:
            score = float(block.get("score", 0.0))
        except (TypeError, ValueError):
            score = 0.0
        results.append({
            "type": str(block.get("type", "unknown")),
            "text": text,
            "confidence": max(0.0, min(1.0, score)),
            "position": _serialise_position(block.get("position")),
            "line_number": block.get("line_number"),
            "needs_teacher_review": True,
        })

    formula_count = sum(
        1 for item in results if item["type"] in {"isolated", "embedding"}
    )
    return {
        "page_number": page_number,
        "engine": "pix2text",
        "blocks": results,
        "block_count": len(results),
        "formula_count": formula_count,
        "review_required": True,
        "warning": (
            "OCR output is a candidate transcription only. It has not been "
            "verified and has not replaced the original PDF text."
        ),
    }
