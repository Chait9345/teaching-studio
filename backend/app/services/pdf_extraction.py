import statistics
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
    """Return non-empty text blocks with coordinates and font-size metadata."""
    blocks: list[dict] = []
    for raw in page.get_text("dict", sort=False).get("blocks", []):
        if raw.get("type") != 0:
            continue
        text = _block_text(raw)
        if not text:
            continue
        x0, y0, x1, y1 = map(float, raw.get("bbox", (0, 0, 0, 0)))
        sizes = [
            float(span.get("size", 0))
            for line in raw.get("lines", [])
            for span in line.get("spans", [])
            if span.get("text", "").strip()
        ]
        blocks.append({
            "text": text,
            "x0": x0,
            "y0": y0,
            "x1": x1,
            "y1": y1,
            "width": max(0.0, x1 - x0),
            "height": max(0.0, y1 - y0),
            "center_x": (x0 + x1) / 2,
            "max_font_size": max(sizes, default=0.0),
        })
    return blocks


def _find_vertical_column_rule(page: pymupdf.Page) -> tuple[float, float, float] | None:
    """
    Detect a drawn vertical column divider.

    Coaching PDFs commonly draw a thin rule between columns. Unlike text-block
    centre heuristics, this is stable when equations/options are fragmented.
    Returns (x, top_y, bottom_y) or None.
    """
    width = float(page.rect.width)
    height = float(page.rect.height)
    candidates: list[tuple[float, float, float]] = []
    try:
        drawings = page.get_drawings()
    except (AttributeError, RuntimeError, ValueError):
        return None

    for drawing in drawings:
        for item in drawing.get("items", []):
            if not item or item[0] != "l":
                continue
            start, end = item[1], item[2]
            if abs(float(start.x) - float(end.x)) > 1.5:
                continue
            y_top, y_bottom = sorted((float(start.y), float(end.y)))
            x = (float(start.x) + float(end.x)) / 2
            if (
                y_bottom - y_top >= height * 0.50
                and width * 0.25 <= x <= width * 0.75
            ):
                candidates.append((x, y_top, y_bottom))

    if not candidates:
        return None

    # A double-stroked divider is common; combine the near-identical rules.
    xs = [candidate[0] for candidate in candidates]
    tops = [candidate[1] for candidate in candidates]
    bottoms = [candidate[2] for candidate in candidates]
    return (
        statistics.median(xs),
        statistics.median(tops),
        statistics.median(bottoms),
    )


def _is_decorative_watermark(block: dict, typical_font_size: float, page_width: float, page_height: float) -> bool:
    """Exclude oversized diagonal/background watermark text, not normal headings."""
    return (
        block["max_font_size"] > max(24.0, typical_font_size * 2.5)
        and block["width"] > page_width * 0.25
        and block["height"] > page_height * 0.20
    )


def _find_column_split(blocks: list[dict], page_width: float) -> float | None:
    """
    Conservative fallback for PDFs without a drawn divider.

    Use the largest centre gap only when it is both substantial relative to
    page width and clearly larger than ordinary within-column spacing.
    """
    candidates = [
        block for block in blocks
        if block["width"] <= page_width * 0.45
        and block["height"] <= 0.25 * page_width
    ]
    if len(candidates) < 4:
        return None

    candidates.sort(key=lambda block: block["center_x"])
    centres = [block["center_x"] for block in candidates]
    gaps = [
        (centres[index + 1] - centres[index], index)
        for index in range(len(centres) - 1)
    ]
    gap, split_index = max(gaps, key=lambda item: item[0])
    typical_gap = statistics.median(value for value, _ in gaps)
    if gap < page_width * 0.12 or gap < typical_gap * 3:
        return None

    left = candidates[: split_index + 1]
    right = candidates[split_index + 1 :]
    if len(left) < 2 or len(right) < 2:
        return None

    split = (centres[split_index] + centres[split_index + 1]) / 2
    if not page_width * 0.30 <= split <= page_width * 0.70:
        return None
    return split


def _layout_aware_page_text(page: pymupdf.Page) -> tuple[str, str]:
    """
    Reconstruct one- and two-column pages while preserving text-block content.

    Prefer an explicit vertical divider when present. This avoids the failure
    mode where fragmented formula blocks make the largest-centre-gap heuristic
    miss an otherwise obvious two-column page.
    """
    page_width = float(page.rect.width)
    page_height = float(page.rect.height)
    blocks = _page_blocks(page)
    if not blocks:
        return "", "single_column"

    all_font_sizes = [
        block["max_font_size"] for block in blocks if block["max_font_size"] > 0
    ]
    typical_font_size = statistics.median(all_font_sizes) if all_font_sizes else 10.0
    blocks = [
        block for block in blocks
        if not _is_decorative_watermark(
            block, typical_font_size, page_width, page_height
        )
    ]

    rule = _find_vertical_column_rule(page)
    if rule is not None:
        split, header_bottom, footer_top = rule
        top_blocks = [block for block in blocks if block["y1"] <= header_bottom + 2]
        bottom_blocks = [block for block in blocks if block["y0"] >= footer_top - 2]
        furniture_ids = {id(block) for block in top_blocks + bottom_blocks}
        body_blocks = [block for block in blocks if id(block) not in furniture_ids]

        key = lambda block: (block["y0"], block["x0"])
        top_blocks.sort(key=key)
        bottom_blocks.sort(key=key)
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

    # Fallback furniture bounds for PDFs without vector divider lines.
    top_limit = min(42.0, page_height * 0.06)
    bottom_limit = page_height * 0.86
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
    """Detect characters commonly produced by broken PDF font-to-Unicode maps."""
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
                # Candidate for OCR/visual review, not a mathematical accuracy score.
                "likely_needs_ocr": char_count < 20 or suspicious_encoding,
                "extraction_method": "native_text",
            })
    finally:
        pdf.close()

    return pages
