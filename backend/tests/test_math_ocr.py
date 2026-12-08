import unittest
from unittest.mock import patch

import pymupdf

from app.services.math_ocr import MathOCRError, recognize_page_math


class FakeRecognizer:
    def recognize_text_formula(self, image, return_text, resized_shape):
        self.image_size = image.size
        assert return_text is False
        assert resized_shape == 1200
        return [
            {
                "type": "isolated",
                "text": r"\\lim_{x \\to 0} \\frac{\\sin x}{x}",
                "score": 0.97,
                "position": [[10, 20], [80, 20], [80, 50], [10, 50]],
                "line_number": 0,
            },
            {
                "type": "text",
                "text": "Evaluate the following limit",
                "score": 0.91,
                "position": [[10, 60], [200, 60], [200, 80], [10, 80]],
                "line_number": 1,
            },
        ]


class MathOCRServiceTests(unittest.TestCase):
    def _pdf(self):
        doc = pymupdf.open()
        page = doc.new_page(width=300, height=400)
        page.insert_text((30, 60), "Test mathematical page", fontsize=14)
        data = doc.tobytes()
        doc.close()
        return data

    @patch("app.services.math_ocr._get_pix2text")
    def test_returns_structured_candidates_and_review_flags(self, get_engine):
        get_engine.return_value = FakeRecognizer()
        result = recognize_page_math(self._pdf(), 1)

        self.assertEqual(result["engine"], "pix2text")
        self.assertEqual(result["formula_count"], 1)
        self.assertEqual(result["block_count"], 2)
        self.assertTrue(result["review_required"])
        self.assertTrue(all(x["needs_teacher_review"] for x in result["blocks"]))
        self.assertEqual(result["blocks"][0]["confidence"], 0.97)
        self.assertEqual(len(result["blocks"][0]["position"]), 4)

    @patch("app.services.math_ocr._get_pix2text")
    def test_rejects_out_of_range_page(self, get_engine):
        with self.assertRaises(MathOCRError):
            recognize_page_math(self._pdf(), 2)
        get_engine.assert_not_called()

    @patch("app.services.math_ocr._get_pix2text")
    def test_rejects_invalid_page_number(self, get_engine):
        with self.assertRaises(MathOCRError):
            recognize_page_math(self._pdf(), 0)
        get_engine.assert_not_called()


if __name__ == "__main__":
    unittest.main()
