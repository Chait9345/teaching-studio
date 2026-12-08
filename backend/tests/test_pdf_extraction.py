import unittest

import pymupdf

from app.services.pdf_extraction import extract_pdf_pages


class PDFExtractionLayoutTests(unittest.TestCase):
    def _make_pdf(self, draw):
        document = pymupdf.open()
        page = document.new_page(width=600, height=800)
        draw(page)
        content = document.tobytes()
        document.close()
        return content

    def test_two_column_page_reads_left_column_before_right_column(self):
        def draw(page):
            page.insert_textbox(
                pymupdf.Rect(40, 60, 270, 300),
                "LEFT COLUMN QUESTION 1\nLEFT COLUMN OPTION A\nLEFT COLUMN QUESTION 2",
                fontsize=12,
            )
            page.insert_textbox(
                pymupdf.Rect(330, 60, 560, 300),
                "RIGHT COLUMN QUESTION 3\nRIGHT COLUMN OPTION A\nRIGHT COLUMN QUESTION 4",
                fontsize=12,
            )

        pages = extract_pdf_pages(self._make_pdf(draw))
        text = pages[0]["text_content"]

        self.assertLess(text.index("LEFT COLUMN QUESTION 1"), text.index("RIGHT COLUMN QUESTION 3"))
        self.assertLess(text.index("LEFT COLUMN QUESTION 2"), text.index("RIGHT COLUMN QUESTION 3"))
        self.assertTrue(pages[0]["has_text"])
        self.assertEqual(pages[0]["page_number"], 1)

    def test_single_column_page_preserves_top_to_bottom_order(self):
        def draw(page):
            page.insert_text((50, 80), "FIRST LINE", fontsize=12)
            page.insert_text((50, 140), "SECOND LINE", fontsize=12)
            page.insert_text((50, 200), "THIRD LINE", fontsize=12)

        pages = extract_pdf_pages(self._make_pdf(draw))
        text = pages[0]["text_content"]

        self.assertLess(text.index("FIRST LINE"), text.index("SECOND LINE"))
        self.assertLess(text.index("SECOND LINE"), text.index("THIRD LINE"))

    def test_empty_page_is_flagged_for_review(self):
        pages = extract_pdf_pages(self._make_pdf(lambda page: None))

        self.assertEqual(pages[0]["char_count"], 0)
        self.assertFalse(pages[0]["has_text"])
        self.assertTrue(pages[0]["likely_needs_ocr"])


if __name__ == "__main__":
    unittest.main()
