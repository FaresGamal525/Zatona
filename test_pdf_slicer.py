"""Unit and integration tests for pdf_slicer.py."""

from __future__ import annotations

import ast
import tempfile
import unicodedata
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch

import pymupdf

import pdf_slicer


def _make_pixmap(width: int, height: int, rgb: tuple[int, int, int]) -> pymupdf.Pixmap:
    """Create a solid-color RGB Pixmap for real PDF image insertion tests."""
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, width, height), 0)
    pix.set_rect(pix.irect, rgb)
    return pix


class TestPdfSlicerStaticAndAPI(unittest.TestCase):
    """Verify syntax, static cleanliness, and error validation contracts."""

    def test_syntax_and_no_duplicates_or_unused_private_symbols(self) -> None:
        source = Path("pdf_slicer.py").read_text(encoding="utf-8")
        tree = ast.parse(source)

        top_defs = [
            node.name
            for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.ClassDef))
        ]
        top_assigns = [
            target.id
            for node in tree.body
            if isinstance(node, ast.Assign)
            for target in node.targets
            if isinstance(target, ast.Name)
        ]
        self.assertEqual(
            {k: v for k, v in Counter(top_defs).items() if v > 1},
            {},
        )
        self.assertEqual(
            {k: v for k, v in Counter(top_assigns).items() if v > 1},
            {},
        )

        used_names = {
            node.id for node in ast.walk(tree) if isinstance(node, ast.Name)
        }
        unused_private = [
            name
            for name in top_defs + top_assigns
            if name.startswith("_") and name not in used_names
        ]
        self.assertEqual(unused_private, [])

    def test_input_validation_errors(self) -> None:
        with self.assertRaises(TypeError):
            pdf_slicer.extract_blocks(123)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            pdf_slicer.extract_blocks("   ")
        with self.assertRaises(FileNotFoundError):
            pdf_slicer.extract_blocks("storage/uploads/does_not_exist_12345.pdf")
        with self.assertRaises(IsADirectoryError):
            pdf_slicer.extract_blocks("storage")
        with self.assertRaises(ValueError):
            pdf_slicer.extract_blocks("pdf_slicer.py")

        with tempfile.TemporaryDirectory() as tmp:
            bad_pdf = Path(tmp) / "corrupt.pdf"
            bad_pdf.write_bytes(b"not a valid pdf")
            with self.assertRaises(pdf_slicer.PDFExtractionError):
                pdf_slicer.extract_blocks(bad_pdf)

        real_pdf = Path("storage/uploads/test.pdf")
        with self.assertRaises(ValueError):
            pdf_slicer.crop_block_to_image(real_pdf, 0, [0, 0, 10, 10], "out.png")
        with self.assertRaises(ValueError):
            pdf_slicer.crop_block_to_image(real_pdf, 1, [20, 10, 10, 30], "out.png")
        with self.assertRaises(ValueError):
            pdf_slicer.crop_block_to_image(real_pdf, 1, [0, 0, 10, 10], "out.png", dpi=0)
        with self.assertRaises(ValueError):
            pdf_slicer.render_heatmap(
                real_pdf,
                1,
                [{"bbox": [0, 0, 10, 10], "error_rate": 1.2}],
                "hm.png",
            )


class TestPdfSlicerRealAndFeaturePDFs(unittest.TestCase):
    """Integration tests on real PDFs and comprehensive feature PDFs."""

    def test_real_test_pdf_and_single_pass_find_tables(self) -> None:
        real_pdf = Path("storage/uploads/test.pdf")
        self.assertTrue(real_pdf.exists(), "storage/uploads/test.pdf must exist")

        find_tables_calls = 0
        orig_find_tables = pymupdf.Page.find_tables

        def counted_find_tables(page_self: pymupdf.Page, *args: object, **kwargs: object):
            nonlocal find_tables_calls
            find_tables_calls += 1
            return orig_find_tables(page_self, *args, **kwargs)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(pymupdf.Page, "find_tables", counted_find_tables):
                result = pdf_slicer.process_uploaded_pdf(
                    real_pdf, root / "crops", root / "outputs"
                )

        self.assertEqual(result["total_pages"], 19)
        # find_tables must be called once per page (not twice).
        self.assertEqual(find_tables_calls, 19)
        self.assertEqual(result["total_tables"], 15)
        self.assertEqual(result["total_drawings"], 2)
        self.assertEqual(len(result["crop_paths"]), 17)
        for blk in result["blocks"]:
            self.assertEqual(
                list(blk.keys()), ["block_index", "page_num", "bbox", "text"]
            )
            self.assertGreaterEqual(blk["page_num"], 1)
            self.assertLessEqual(blk["page_num"], 19)

    def test_arabic_english_tables_images_drawings_and_margins(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pdf_path = root / "bilingual_lecture.pdf"
            doc = pymupdf.open()

            for pno in range(3):
                page = doc.new_page(width=600, height=800)
                # Repeated header & footer on all 3 pages -> must be removed.
                page.insert_text((50, 22), "CS202 Lecture Notes", fontsize=9)
                page.insert_text((500, 782), f"Page {pno + 1} of 3", fontsize=9)

                if pno == 0:
                    # Non-repeated important note in top 5% (y=30) -> must be preserved.
                    page.insert_text((40, 34), "Important Syllabus Update", fontsize=11)
                    # English heading + paragraph.
                    page.insert_text((40, 90), "Introduction to Statistics", fontsize=18)
                    page.insert_text(
                        (40, 114),
                        "Descriptive statistics summarize sample distributions cleanly.",
                        fontsize=11,
                    )
                    # Arabic text.
                    page.insert_htmlbox(
                        pymupdf.Rect(300, 160, 540, 210),
                        "<p dir='rtl' style='font-size:14px'>القضية السكانية في مصر</p>",
                    )
                    # Bordered 3x3 table.
                    shape = page.new_shape()
                    x_cols = [50, 200, 350, 520]
                    y_rows = [240, 280, 320, 360]
                    for y in y_rows:
                        shape.draw_line((x_cols[0], y), (x_cols[-1], y))
                    for x in x_cols:
                        shape.draw_line((x, y_rows[0]), (x, y_rows[-1]))
                    shape.finish(color=(0, 0, 0), width=1)
                    shape.commit()
                    table_data = [
                        ["Topic", "Score", "Status"],
                        ["Mean", "88%", "Good"],
                        ["Variance", "42%", "Weak"],
                    ]
                    for r_idx, row in enumerate(table_data):
                        for c_idx, val in enumerate(row):
                            page.insert_text(
                                (x_cols[c_idx] + 10, y_rows[r_idx] + 24),
                                val,
                                fontsize=11,
                            )
                elif pno == 1:
                    # Multiple images + negative-edge diagram + tiny icon ignored.
                    shared = _make_pixmap(90, 70, (20, 130, 210))
                    page.insert_image(pymupdf.Rect(40, 100, 130, 170), pixmap=shared)
                    page.insert_image(pymupdf.Rect(180, 100, 270, 170), pixmap=shared)
                    page.insert_image(
                        pymupdf.Rect(520, 100, 528, 108),
                        pixmap=_make_pixmap(8, 8, (120, 120, 120)),
                    )
                    diag = page.new_shape()
                    diag.draw_rect(pymupdf.Rect(-5, 240, 200, 360))
                    diag.draw_circle((100, 300), 35)
                    diag.draw_line((0, 240), (200, 360))
                    diag.finish(color=(0, 0, 1), width=2)
                    diag.commit()
                else:
                    page.insert_text((40, 140), "Closing summary block.", fontsize=11)

            doc.save(str(pdf_path))
            doc.close()

            result = pdf_slicer.process_uploaded_pdf(
                pdf_path, root / "crops", root / "outputs"
            )
            self.assertEqual(result["total_pages"], 3)
            self.assertEqual(result["total_tables"], 1)
            self.assertEqual(result["total_images"], 2)
            self.assertEqual(result["total_drawings"], 1)
            self.assertEqual(len(result["crop_paths"]), 4)
            for crop_file in result["crop_paths"]:
                self.assertTrue(Path(crop_file).exists())

            texts = [b["text"] for b in result["blocks"]]
            self.assertFalse(any("CS202 Lecture Notes" in t for t in texts))
            self.assertFalse(any("Page " in t and " of 3" in t for t in texts))
            self.assertIn("Important Syllabus Update", texts)
            self.assertTrue(
                any(
                    "Introduction to Statistics" in t
                    and "Descriptive statistics" in t
                    for t in texts
                )
            )
            normalized_texts = [unicodedata.normalize("NFKC", t) for t in texts]
            self.assertTrue(
                any("مصر" in t and "في" in t for t in normalized_texts),
                normalized_texts,
            )

            drawing_blk = next(
                b for b in result["blocks"] if b["page_num"] == 2 and b["bbox"][3] > 300
            )
            self.assertEqual(drawing_blk["bbox"][0], 0.0)

    def test_two_column_spanning_order(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pdf_path = root / "two_col.pdf"
            doc = pymupdf.open()
            page = doc.new_page(width=600, height=800)

            page.insert_text(
                (40, 80),
                "Top Full-Width Title Spanning Across Both Page Columns",
                fontsize=18,
            )
            page.insert_text((40, 150), "Upper Left One.\nLine two.", fontsize=11)
            page.insert_text((330, 150), "Upper Right One.\nLine two.", fontsize=11)
            page.insert_text(
                (40, 260),
                "Middle Spanning Heading Across Entire Page Width",
                fontsize=16,
            )
            page.insert_text(
                (40, 282),
                "Middle spanning paragraph stretching across the full width of the page.",
                fontsize=11,
            )
            page.insert_text((40, 380), "Lower Left Two.\nLine two.", fontsize=11)
            page.insert_text((330, 380), "Lower Right Two.\nLine two.", fontsize=11)

            doc.save(str(pdf_path))
            doc.close()

            pages, blocks = pdf_slicer.extract_blocks(pdf_path)
            self.assertEqual(pages, 1)
            texts = [b["text"] for b in blocks]
            expected = [
                "Top Full-Width Title",
                "Upper Left One",
                "Upper Right One",
                "Middle Spanning Heading",
                "Lower Left Two",
                "Lower Right Two",
            ]
            positions = [
                next(i for i, t in enumerate(texts) if pat in t) for pat in expected
            ]
            self.assertEqual(positions, sorted(positions), texts)

    def test_single_crop_failure_does_not_stop_remaining_crops(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pdf_path = root / "three_images.pdf"
            doc = pymupdf.open()
            page = doc.new_page(width=600, height=800)
            page.insert_image(
                pymupdf.Rect(40, 100, 160, 200), pixmap=_make_pixmap(120, 100, (255, 0, 0))
            )
            page.insert_image(
                pymupdf.Rect(200, 100, 320, 200), pixmap=_make_pixmap(120, 100, (0, 255, 0))
            )
            page.insert_image(
                pymupdf.Rect(360, 100, 480, 200), pixmap=_make_pixmap(120, 100, (0, 0, 255))
            )
            doc.save(str(pdf_path))
            doc.close()

            orig_crop = pdf_slicer.crop_block_to_image
            call_count = 0

            def fail_first_crop(*args: object, **kwargs: object) -> str:
                nonlocal call_count
                call_count += 1
                if call_count == 1:
                    raise OSError("Simulated disk write failure on first crop")
                return orig_crop(*args, **kwargs)  # type: ignore[arg-type]

            with patch("pdf_slicer.crop_block_to_image", side_effect=fail_first_crop):
                result = pdf_slicer.process_uploaded_pdf(
                    pdf_path, root / "crops", root / "outputs"
                )

            self.assertEqual(result["total_images"], 3)
            self.assertEqual(len(result["crop_paths"]), 2)
            self.assertEqual(len(result["warnings"]), 1)
            self.assertIn("Failed to crop img block", result["warnings"][0])
            for saved in result["crop_paths"]:
                self.assertTrue(Path(saved).exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
