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
                pymupdf.Rect(40, 60, 270, 150),
                "LEFT COLUMN QUESTION 1\nLEFT COLUMN OPTION A",
                fontsize=12,
            )
            page.insert_textbox(
                pymupdf.Rect(40, 180, 270, 270),
                "LEFT COLUMN QUESTION 2\nLEFT COLUMN OPTION B",
                fontsize=12,
            )
            page.insert_textbox(
                pymupdf.Rect(330, 60, 560, 150),
                "RIGHT COLUMN QUESTION 3\nRIGHT COLUMN OPTION A",
                fontsize=12,
            )
            page.insert_textbox(
                pymupdf.Rect(330, 180, 560, 270),
                "RIGHT COLUMN QUESTION 4\nRIGHT COLUMN OPTION B",
                fontsize=12,
            )

        pages = extract_pdf_pages(self._make_pdf(draw))
        text = pages[0]["text_content"]

        self.assertLess(text.index("LEFT COLUMN QUESTION 1"), text.index("LEFT COLUMN QUESTION 2"))
        self.assertLess(text.index("LEFT COLUMN QUESTION 2"), text.index("RIGHT COLUMN QUESTION 3"))
        self.assertLess(text.index("RIGHT COLUMN QUESTION 3"), text.index("RIGHT COLUMN QUESTION 4"))
        self.assertTrue(pages[0]["has_text"])
        self.assertEqual(pages[0]["page_number"], 1)

    def test_explicit_divider_handles_fragmented_blocks_and_watermark(self):
        def draw(page):
            page.draw_line((300, 45), (300, 755), color=(0, 0, 0), width=1)
            page.insert_text((45, 80), "LEFT QUESTION 1", fontsize=11)
            page.insert_text((45, 150), "LEFT OPTION A", fontsize=11)
            page.insert_text((45, 220), "LEFT QUESTION 2", fontsize=11)
            page.insert_text((330, 90), "RIGHT QUESTION 3", fontsize=11)
            page.insert_text((330, 170), "RIGHT OPTION A", fontsize=11)
            page.insert_text((330, 250), "RIGHT QUESTION 4", fontsize=11)
            page.insert_textbox(
                pymupdf.Rect(130, 280, 470, 570),
                "WATERMARK",
                fontsize=72,
                rotate=45,
                color=(0.8, 0.8, 0.8),
            )

        pages = extract_pdf_pages(self._make_pdf(draw))
        text = pages[0]["text_content"]

        self.assertLess(text.index("LEFT QUESTION 1"), text.index("LEFT QUESTION 2"))
        self.assertLess(text.index("LEFT QUESTION 2"), text.index("RIGHT QUESTION 3"))
        self.assertLess(text.index("RIGHT QUESTION 3"), text.index("RIGHT QUESTION 4"))
        self.assertNotIn("WATERMARK", text)

    def test_explicit_divider_preserves_single_occupied_column(self):
        def draw(page):
            page.draw_line((300, 45), (300, 755), color=(0, 0, 0), width=1)
            page.insert_text((45, 80), "FIRST FORMULA", fontsize=11)
            page.insert_text((45, 150), "SECOND FORMULA", fontsize=11)
            page.insert_text((45, 220), "THIRD FORMULA", fontsize=11)

        pages = extract_pdf_pages(self._make_pdf(draw))
        text = pages[0]["text_content"]

        self.assertLess(text.index("FIRST FORMULA"), text.index("SECOND FORMULA"))
        self.assertLess(text.index("SECOND FORMULA"), text.index("THIRD FORMULA"))

    def test_single_column_page_preserves_top_to_bottom_order(self):
        def draw(page):
            page.insert_text((50, 80), "FIRST LINE", fontsize=12)
            page.insert_text((50, 140), "SECOND LINE", fontsize=12)
            page.insert_text((50, 200), "THIRD LINE", fontsize=12)

        pages = extract_pdf_pages(self._make_pdf(draw))
        text = pages[0]["text_content"]

        self.assertLess(text.index("FIRST LINE"), text.index("SECOND LINE"))
        self.assertLess(text.index("SECOND LINE"), text.index("THIRD LINE"))

    def test_two_column_page_keeps_header_and_footer_without_interleaving(self):
        def draw(page):
            page.insert_text((40, 25), "DOCUMENT HEADER", fontsize=10)
            page.draw_line((300, 49), (300, 755), color=(0, 0, 0), width=1)
            page.insert_textbox(
                pymupdf.Rect(40, 70, 275, 120),
                "LEFT QUESTION 1",
                fontsize=11,
            )
            page.insert_textbox(
                pymupdf.Rect(40, 150, 275, 200),
                "LEFT QUESTION 2",
                fontsize=11,
            )
            page.insert_textbox(
                pymupdf.Rect(325, 70, 560, 120),
                "RIGHT QUESTION 3",
                fontsize=11,
            )
            page.insert_textbox(
                pymupdf.Rect(325, 150, 560, 200),
                "RIGHT QUESTION 4",
                fontsize=11,
            )
            page.insert_text((40, 785), "DOCUMENT FOOTER", fontsize=10)

        pages = extract_pdf_pages(self._make_pdf(draw))
        text = pages[0]["text_content"]

        self.assertLess(text.index("DOCUMENT HEADER"), text.index("LEFT QUESTION 1"))
        self.assertLess(text.index("LEFT QUESTION 1"), text.index("LEFT QUESTION 2"))
        self.assertLess(text.index("LEFT QUESTION 2"), text.index("RIGHT QUESTION 3"))
        self.assertLess(text.index("RIGHT QUESTION 3"), text.index("RIGHT QUESTION 4"))
        self.assertLess(text.index("RIGHT QUESTION 4"), text.index("DOCUMENT FOOTER"))

    def test_private_use_math_glyph_is_flagged_for_review(self):
        def draw(page):
            page.insert_text((50, 80), "Math symbol: \uf0ae", fontsize=12)

        pages = extract_pdf_pages(self._make_pdf(draw))
        self.assertTrue(pages[0]["likely_needs_ocr"])

    def test_empty_page_is_flagged_for_review(self):
        pages = extract_pdf_pages(self._make_pdf(lambda page: None))

        self.assertEqual(pages[0]["char_count"], 0)
        self.assertFalse(pages[0]["has_text"])
        self.assertTrue(pages[0]["likely_needs_ocr"])


if ( __name__ == "__main__" ):
    unittest.main()
