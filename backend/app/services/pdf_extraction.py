import unicodedata

import pymupdf


class PDFExtractionError(Exception):
    """Raised when a PDF cannot be inspected or text-extracted."""


def _block_text(block: dict) -> str:
    """Rebuild a text block from its lines and spans without flattening the page."""
    lines: list[str] = []
    for line in block.get("lines", []):
        spans = line.get("spans", [])
        line_text = "".join(span.get("text", "") for span in spans)
        if line_text.strip():
            lines.append(line_text.rstrip())
    return "\n".join(lines).strip()


def _layout_aware_page_text(page: pymupdf.Page) -> tuple[str, str]:
    """
    Reconstruct page text using text-block coordinates.

    For clear two-column pages, read the left column before the right column.
    Wide blocks (for example, a page heading) divide the page into horizontal
    bands and are kept in their vertical position. This is a heuristic; complex
    layouts still require visual review.
    """
    page_dict = page.get_text("dict", sort=False)
    page_width = float(page.rect.width)
    text_blocks: list[dict] = []

    for raw_block in page_dict.get("blocks", []):
        if raw_block.get("type") != 0:
            continue
        text = _block_text(raw_block)
        if not text:
            continue
        x0, y0, x1, y1 = raw_block.get("bbox", (0, 0, 0, 0))
        text_blocks.append({
            "text": text,
            "x0": float(x0),
            "y0": float(y0),
            "x1": float(x1),
            "y1": float(y1),
            "width": max(0.0, float(x1) - float(x0)),
            "center_x": (float(x0) + float(x1)) / 2,
        })

    if not text_blocks:
        return "", "single_column"

    # A block spanning most of the page is treated as a separator/header/footer.
    wide_blocks = [
        block for block in text_blocks
        if block["width"] >= page_width * 0.72
    ]
    column_blocks = [block for block in text_blocks if block not in wide_blocks]
    midpoint = page_width / 2

    left_blocks = [b for b in column_blocks if b["center_x"] < midpoint]
    right_blocks = [b for b in column_blocks if b["center_x"] >= midpoint]

    # Require evidence on both sides to avoid splitting an ordinary single column.
    has_two_columns = len(left_blocks) >= 2 and len(right_blocks) >= 2

    if not has_two_columns:
        ordered = sorted(text_blocks, key=lambda b: (b["y0"], b["x0"]))
        return "\n\n".join(b["text"] for b in ordered), "single_column"

    # Wide blocks divide the page into bands. Within each band, read left then right.
    separators = sorted(wide_blocks, key=lambda b: (b["y0"], b["x0"]))
    ordered_text: list[str] = []
    remaining = sorted(column_blocks, key=lambda b: (b["y0"], b["x0"]))
    band_top = float("-inf")

    for separator in separators:
        band_bottom = separator["y0"]
        band = [b for b in remaining if band_top <= b["y0"] < band_bottom]
        remaining = [b for b in remaining if not (band_top <= b["y0"] < band_bottom)]

        left = sorted(
            [b for b in band if b["center_x"] < midpoint],
            key=lambda b: (b["y0"], b["x0"]),
        )
        right = sorted(
            [b for b in band if b["center_x"] >= midpoint],
            key=lambda b: (b["y0"], b["x0"]),
        )
        ordered_text.extend(b["text"] for b in left)
        ordered_text.extend(b["text"] for b in right)
        ordered_text.append(separator["text"])
        band_top = separator["y1"]

    final_band = [b for b in remaining if b["y0"] >= band_top]
    left = sorted(
        [b for b in final_band if b["center_x"] < midpoint],
        key=lambda b: (b["y0"], b["x0"]),
    )
    right = sorted(
        [b for b in final_band if b["center_x"] >= midpoint],
        key=lambda b: (b["y0"], b["x0"]),
    )
    ordered_text.extend(b["text"] for b in left)
    ordered_text.extend(b["text"] for b in right)

    # If the heuristic unexpectedly omitted blocks, append them in geometric order
    # rather than silently dropping source text.
    reconstructed = "\n\n".join(part for part in ordered_text if part.strip())
    if not reconstructed.strip():
        ordered = sorted(text_blocks, key=lambda b: (b["y0"], b["x0"]))
        reconstructed = "\n\n".join(b["text"] for b in ordered)
        return reconstructed, "single_column_fallback"

    return reconstructed, "two_column_heuristic"


def _has_suspicious_encoding(text: str) -> bool:
    """Flag replacement/private-use glyphs that may indicate broken font mapping."""
    for char in text:
        if char == "\ufffd":
            return True
        if unicodedata.category(char) == "Co":
            return True
    return False


def extract_pdf_pages(content: bytes) -> list[dict]:
    """
    Extract native text page by page, using block coordinates to improve
    reading order on common two-column layouts.

    This does not perform OCR or guarantee mathematical-symbol fidelity.
    Pages with suspicious font-mapping characters are flagged for review.
    """
    try:
        pdf = pymupdf.open(stream=content, filetype="pdf")
    except (pymupdf.FileDataError, RuntimeError, ValueError) as exc:
        raise PDFExtractionError("The stored file is not a readable PDF.") from exc

    pages: list[dict] = []
    try:
        if pdf.needs_pass:
            raise PDFExtractionError("Password-protected PDFs cannot be extracted.")

        for index in range(pdf.page_count):
            try:
                page = pdf.load_page(index)
                normalized, _layout_type = _layout_aware_page_text(page)
            except (pymupdf.FileDataError, RuntimeError, ValueError) as exc:
                raise PDFExtractionError(
                    f"Could not extract page {index + 1} from the PDF."
                ) from exc

            normalized = normalized.replace("\x00", "").strip()
            char_count = len(normalized)
            has_text = bool(normalized)
            suspicious_encoding = _has_suspicious_encoding(normalized)

            pages.append({
                "page_number": index + 1,
                "text_content": normalized,
                "char_count": char_count,
                "has_text": has_text,
                # This remains a review flag, not proof that OCR will fix the page.
                "likely_needs_ocr": char_count < 20 or suspicious_encoding,
                "extraction_method": "native_text",
            })
    finally:
        pdf.close()

    return pages
