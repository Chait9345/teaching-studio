import unicodedata

import pymupdf


class PDFExtractionError(Exception):
    """Raised when a PDF cannot be inspected or text-extracted."""


def _block_text(block: dict) -> str:
    """Rebuild a text block from its lines and spans without flattening the page."""
    lines: list[str] = []
    for line in block.get("lines", []):
        line_text = "".join(span.get("text", "") for span in line.get("spans", []))
        if line_text.strip():
            lines.append(line_text.rstrip())
    return "\n".join(lines).strip()


def _layout_aware_page_text(page: pymupdf.Page) -> tuple[str, str]:
    """
    Reconstruct text by column, not by alternating horizontal bands.

    The previous implementation treated many ordinary text blocks as wide
    separators. On dense question sheets this caused the left and right
    columns to interleave. This version uses block centres to split a clear
    two-column page at its horizontal midpoint, then reads each column
    top-to-bottom. Page-wide headers/footers are kept outside the columns.
    """
    page_dict = page.get_text("dict", sort=False)
    page_width = float(page.rect.width)
    blocks: list[dict] = []

    for raw in page_dict.get("blocks", []):
        if raw.get("type") != 0:
            continue
        text = _block_text(raw)
        if not text:
            continue
        x0, y0, x1, y1 = map(float, raw.get("bbox", (0, 0, 0, 0)))
        blocks.append({
            "text": text,
            "x0": x0,
            "y0": y0,
            "x1": x1,
            "y1": y1,
            "width": max(0.0, x1 - x0),
            "center_x": (x0 + x1) / 2,
        })

    if not blocks:
        return "", "single_column"

    # Only genuinely page-spanning blocks are kept outside the column streams.
    wide_threshold = page_width * 0.78
    wide_blocks = [b for b in blocks if b["width"] >= wide_threshold]
    body_blocks = [b for b in blocks if b["width"] < wide_threshold]

    midpoint = page_width / 2
    left = [b for b in body_blocks if b["center_x"] < midpoint]
    right = [b for b in body_blocks if b["center_x"] >= midpoint]

    # Require multiple blocks on each side and meaningful horizontal separation.
    # This avoids treating a normal single-column page as two columns.
    has_two_columns = len(left) >= 3 and len(right) >= 3
    if has_two_columns:
        left_extent = max(b["x1"] for b in left)
        right_extent = min(b["x0"] for b in right)
        has_gutter = right_extent - left_extent >= -page_width * 0.035
        has_two_columns = has_gutter

    if not has_two_columns:
        ordered = sorted(blocks, key=lambda b: (b["y0"], b["x0"]))
        return "\n\n".join(b["text"] for b in ordered), "single_column"

    key = lambda b: (b["y0"], b["x0"])
    left.sort(key=key)
    right.sort(key=key)

    # Page-wide headers and footers should not split the question columns.
    # Keep top-page material before both columns and bottom-page material after.
    body_top = min(b["y0"] for b in body_blocks)
    body_bottom = max(b["y1"] for b in body_blocks)
    top_wide = sorted(
        [b for b in wide_blocks if b["y1"] <= body_top + 8],
        key=key,
    )
    bottom_wide = sorted(
        [b for b in wide_blocks if b["y0"] >= body_bottom - 8],
        key=key,
    )
    middle_wide = sorted(
        [b for b in wide_blocks if b not in top_wide and b not in bottom_wide],
        key=key,
    )

    ordered = (
        top_wide
        + left
        + middle_wide
        + right
        + bottom_wide
    )
    return "\n\n".join(b["text"] for b in ordered), "two_column"


def _has_suspicious_encoding(text: str) -> bool:
    """Flag replacement/private-use glyphs that may indicate broken font mapping."""
    return any(
        char == "\ufffd" or unicodedata.category(char) == "Co"
        for char in text
    )


def extract_pdf_pages(content: bytes) -> list[dict]:
    """
    Extract native text page by page.

    Column ordering is heuristic. This function does not perform OCR and
    cannot guarantee that mathematical notation survives font decoding.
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
                # A review flag only; OCR may not repair mathematical font maps.
                "likely_needs_ocr": char_count < 20 or suspicious_encoding,
                "extraction_method": "native_text",
            })
    finally:
        pdf.close()

    return pages
