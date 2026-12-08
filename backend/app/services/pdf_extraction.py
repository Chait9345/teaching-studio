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


def _page_blocks(page: pymupdf.Page) -> list[dict]:
    """Return non-empty text blocks with their page coordinates."""
    blocks: list[dict] = []
    for raw in page.get_text("dict", sort=False).get("blocks", []):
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
    return blocks


def _find_column_split(blocks: list[dict], page_width: float) -> float | None:
    """
    Find a real horizontal gutter using the largest gap between block centres.

    Requiring a substantial gap and multiple reasonably narrow blocks on both
    sides avoids treating ordinary single-column pages as two columns.
    """
    candidates = sorted(blocks, key=lambda block: block["center_x"])
    if len(candidates) < 4:
        return None

    centres = [block["center_x"] for block in candidates]
    gaps = [
        (centres[index + 1] - centres[index], index)
        for index in range(len(centres) - 1)
    ]
    gap, split_index = max(gaps, key=lambda item: item[0])
    if gap < page_width * 0.12:
        return None

    left = candidates[: split_index + 1]
    right = candidates[split_index + 1 :]
    if len(left) < 2 or len(right) < 2:
        return None

    # Blocks spanning most of the page are not evidence of either column.
    max_column_width = page_width * 0.72
    if any(block["width"] > max_column_width for block in left + right):
        return None

    split = (centres[split_index] + centres[split_index + 1]) / 2
    if split < page_width * 0.30 or split > page_width * 0.70:
        return None
    return split


def _layout_aware_page_text(page: pymupdf.Page) -> tuple[str, str]:
    """
    Reconstruct common one- and two-column pages while preserving block text.

    This is a reading-order heuristic, not mathematical OCR. Complex pages and
    pages with damaged font maps must still be visually reviewed.
    """
    page_width = float(page.rect.width)
    page_height = float(page.rect.height)
    blocks = _page_blocks(page)
    if not blocks:
        return "", "single_column"

    # Keep running furniture separate. Use relative bounds so both Letter and
    # A4 pages are handled consistently.
    top_limit = min(42.0, page_height * 0.06)
    bottom_limit = max(page_height - 58.0, page_height * 0.92)
    top_blocks = [block for block in blocks if block["y1"] <= top_limit]
    bottom_blocks = [block for block in blocks if block["y0"] >= bottom_limit]
    furniture_ids = {id(block) for block in top_blocks + bottom_blocks}
    body_blocks = [block for block in blocks if id(block) not in furniture_ids]

    split = _find_column_split(body_blocks, page_width)
    key = lambda block: (block["y0"], block["x0"])
    top_blocks.sort(key=key)
    bottom_blocks.sort(key=key)

    if split is None:
        ordered = sorted(blocks, key=key)
        return "\n\n".join(block["text"] for block in ordered), "single_column"

    left = sorted(
        (block for block in body_blocks if block["center_x"] < split),
        key=key,
    )
    right = sorted(
        (block for block in body_blocks if block["center_x"] >= split),
        key=key,
    )
    ordered = top_blocks + left + right + bottom_blocks
    return "\n\n".join(block["text"] for block in ordered), "two_column"


def _has_suspicious_encoding(text: str) -> bool:
    """
    Detect characters commonly produced by broken PDF font-to-Unicode maps.

    Private-use characters are especially important in older coaching PDFs:
    they can represent mathematical glyphs but do not reveal which glyph was
    intended. Do not guess a replacement character.
    """
    suspicious_format_chars = {"\u200b", "\u200c", "\u200d", "\ufeff"}
    return any(
        char == "\ufffd"
        or char in suspicious_format_chars
        or unicodedata.category(char) in {"Co", "Cs", "Cn"}
        for char in text
    )


def extract_pdf_pages(content: bytes) -> list[dict]:
    """
    Extract native text page by page and flag pages requiring visual review.

    Native extraction is deliberately retained as-is. It cannot reliably
    repair missing mathematical glyph mappings; OCR must be a separate,
    explicitly reviewed operation rather than silently replacing formulas.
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
                # This is a review/OCR-candidate flag, not a claim that OCR
                # will correctly recognize mathematical notation.
                "likely_needs_ocr": char_count < 20 or suspicious_encoding,
                "extraction_method": "native_text",
            })
    finally:
        pdf.close()

    return pages
