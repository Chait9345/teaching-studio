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
    Reconstruct text by column rather than alternating horizontal bands.

    The column split uses block centres. Header/footer blocks are kept outside
    the columns so full-width page furniture cannot disrupt question order.
    This remains a heuristic; visual review is required for complex layouts.
    """
    page_dict = page.get_text("dict", sort=False)
    page_width = float(page.rect.width)
    page_height = float(page.rect.height)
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
            "center_x": (x0 + x1) / 2,
        })

    if not blocks:
        return "", "single_column"

    # These margins contain running headers/footers on the supplied coaching PDF.
    top_blocks = [b for b in blocks if b["y1"] <= 38]
    bottom_blocks = [b for b in blocks if b["y0"] >= page_height - 58]
    furniture = top_blocks + bottom_blocks
    body_blocks = [b for b in blocks if b not in furniture]

    midpoint = page_width / 2
    left = [b for b in body_blocks if b["center_x"] < midpoint]
    right = [b for b in body_blocks if b["center_x"] >= midpoint]

    # The supplied two-column pages contain several independent blocks per side.
    # Do not use block-edge overlap as a gutter test: watermark and equation
    # blocks can extend across the visual gutter even when columns are distinct.
    has_two_columns = len(left) >= 2 and len(right) >= 2

    if not has_two_columns:
        ordered = sorted(blocks, key=lambda b: (b["y0"], b["x0"]))
        return "\n\n".join(b["text"] for b in ordered), "single_column"

    key = lambda b: (b["y0"], b["x0"])
    top_blocks.sort(key=key)
    left.sort(key=key)
    right.sort(key=key)
    bottom_blocks.sort(key=key)

    ordered = top_blocks + left + right + bottom_blocks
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
