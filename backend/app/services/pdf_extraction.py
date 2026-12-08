import pymupdf


class PDFExtractionError(Exception):
    """Raised when a PDF cannot be inspected or text-extracted."""


def extract_pdf_pages(content: bytes) -> list[dict]:
    """
    Extract native text from each PDF page.

    The OCR flag is a conservative heuristic, not a claim that a page
    definitely contains a scan. OCR will be implemented separately.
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
            page = pdf.load_page(index)
            # sort=True improves reading order for many multi-column/text PDFs.
            text = page.get_text("text", sort=True)
            normalized = text.replace("\x00", "").strip()
            char_count = len(normalized)
            has_text = bool(normalized)
            # Flag near-empty pages for later OCR review; don't label them as OCR'd.
            likely_needs_ocr = char_count < 20

            pages.append({
                "page_number": index + 1,
                "text_content": normalized,
                "char_count": char_count,
                "has_text": has_text,
                "likely_needs_ocr": likely_needs_ocr,
                "extraction_method": "native_text",
            })
    finally:
        pdf.close()

    return pages
