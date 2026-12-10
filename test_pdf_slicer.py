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
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            with self.assertRaises(IsADirectoryError):
                pdf_slicer.extract_blocks(tmp_dir)

            bad_pdf = tmp_dir / "corrupt.pdf"
            bad_pdf.write_bytes(b"not a valid pdf")
            with self.assertRaises(pdf_slicer.PDFExtractionError):
                pdf_slicer.extract_blocks(bad_pdf)

            sample_pdf = tmp_dir / "sample.pdf"
            doc = pymupdf.open()
            page = doc.new_page(width=400, height=500)
            page.insert_text((40, 80), "Sample validation page.", fontsize=12)
            doc.save(str(sample_pdf))
            doc.close()

            with self.assertRaises(ValueError):
                pdf_slicer.crop_block_to_image(sample_pdf, 0, [0, 0, 10, 10], tmp_dir / "out.png")
            with self.assertRaises(ValueError):
                pdf_slicer.crop_block_to_image(sample_pdf, 1, [20, 10, 10, 30], tmp_dir / "out.png")
            with self.assertRaises(ValueError):
                pdf_slicer.crop_block_to_image(sample_pdf, 1, [0, 0, 10, 10], tmp_dir / "out.png", dpi=0)
            with self.assertRaises(ValueError):
                pdf_slicer.crop_block_to_image(
                    sample_pdf, 1, [0, 0, 10, 10], tmp_dir / "out.png", padding=-1.0
                )
            with self.assertRaises(TypeError):
                pdf_slicer.crop_block_to_image(
                    sample_pdf, 1, [0, 0, 10, 10], tmp_dir / "out.png", padding=True  # type: ignore[arg-type]
                )
            with self.assertRaises(ValueError):
                pdf_slicer.render_heatmap(
                    sample_pdf,
                    1,
                    [{"bbox": [0, 0, 10, 10], "error_rate": 1.2}],
                    tmp_dir / "hm.png",
                )


class TestPdfSlicerRealAndFeaturePDFs(unittest.TestCase):
    """Integration tests on real PDFs and comprehensive feature PDFs."""

    def test_real_test_pdf_and_single_pass_find_tables(self) -> None:
        find_tables_calls = 0
        orig_find_tables = pymupdf.Page.find_tables

        def counted_find_tables(page_self: pymupdf.Page, *args: object, **kwargs: object):
            nonlocal find_tables_calls
            find_tables_calls += 1
            return orig_find_tables(page_self, *args, **kwargs)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            generated_pdf = root / "multi_table.pdf"
            doc = pymupdf.open()
            for pno in range(2):
                page = doc.new_page(width=600, height=800)
                shape = page.new_shape()
                x_cols = [60, 220, 380]
                y_rows = [120, 160, 200]
                for y in y_rows:
                    shape.draw_line((x_cols[0], y), (x_cols[-1], y))
                for x in x_cols:
                    shape.draw_line((x, y_rows[0]), (x, y_rows[-1]))
                shape.finish(color=(0, 0, 0), width=1)
                shape.commit()
                for r_idx, row in enumerate([["H1", "H2"], [f"R{pno}", "V"]]):
                    for c_idx, val in enumerate(row):
                        page.insert_text((x_cols[c_idx] + 10, y_rows[r_idx] + 24), val, fontsize=11)
            doc.save(str(generated_pdf))
            doc.close()

            with patch.object(pymupdf.Page, "find_tables", counted_find_tables):
                gen_result = pdf_slicer.process_uploaded_pdf(
                    generated_pdf, root / "gen_crops", root / "gen_outputs"
                )
            self.assertEqual(gen_result["total_pages"], 2)
            # find_tables must be called once per page (not twice).
            self.assertEqual(find_tables_calls, 2)
            self.assertEqual(gen_result["total_tables"], 2)

            real_pdf = Path("storage/uploads/test.pdf")
            if real_pdf.exists():
                find_tables_calls = 0
                with patch.object(pymupdf.Page, "find_tables", counted_find_tables):
                    result = pdf_slicer.process_uploaded_pdf(
                        real_pdf, root / "crops", root / "outputs"
                    )
                self.assertEqual(result["total_pages"], 19)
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

    def test_safe_padding_dpi_scaling_and_non_overlapping_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pdf_path = root / "margin_test.pdf"
            doc = pymupdf.open()
            page = doc.new_page(width=500, height=600)

            # Unrelated dark text ending at y~112, only 8pt above the figure at y=120.
            page.insert_text((80, 110), "UNRELATED LINE ABOVE", fontsize=12, color=(0, 0, 0))
            # Red figure bbox [80, 120, 260, 220].
            page.insert_image(
                pymupdf.Rect(80, 120, 260, 220),
                pixmap=_make_pixmap(180, 100, (220, 30, 30)),
            )
            doc.save(str(pdf_path))
            doc.close()

            out_144 = root / "crop_144.png"
            out_288 = root / "crop_288.png"
            pdf_slicer.crop_block_to_image(
                pdf_path, 1, [80, 120, 260, 220], out_144, dpi=144
            )
            pdf_slicer.crop_block_to_image(
                pdf_path, 1, [80, 120, 260, 220], out_288, dpi=288
            )

            pix_144 = pymupdf.Pixmap(str(out_144))
            pix_288 = pymupdf.Pixmap(str(out_288))
            # Open sides get 12pt padding -> width = 180 + 24 = 204pt -> 408px at 144dpi, 816px at 288dpi.
            self.assertAlmostEqual(pix_144.width, 408, delta=3)
            self.assertAlmostEqual(pix_288.width, 816, delta=4)
            # No unrelated black text pixels should bleed into the top row of the crop.
            top_row_dark_pixels = sum(
                1
                for x in range(pix_144.width)
                if sum(pix_144.pixel(x, 0)[:3]) < 150
            )
            self.assertEqual(top_row_dark_pixels, 0)

    def test_merges_tiled_images_composite_drawings_and_axis_labels(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pdf_path = root / "composite_fig.pdf"
            doc = pymupdf.open()
            page = doc.new_page(width=600, height=800)

            # Two split tiles of the same figure (2pt vertical gap) + attached vector arrow + short axis label.
            page.insert_image(
                pymupdf.Rect(50, 100, 170, 140),
                pixmap=_make_pixmap(120, 40, (40, 100, 200)),
            )
            page.insert_image(
                pymupdf.Rect(50, 142, 170, 185),
                pixmap=_make_pixmap(120, 43, (40, 100, 200)),
            )
            arrow = page.new_shape()
            arrow.draw_rect(pymupdf.Rect(166, 120, 230, 170))
            arrow.draw_line((170, 145), (225, 145))
            arrow.finish(color=(0, 0, 0), width=2)
            arrow.commit()
            page.insert_text((85, 196), "Axis A", fontsize=10)

            # Separate distant image (gap > 100pt) must stay distinct.
            page.insert_image(
                pymupdf.Rect(360, 100, 480, 185),
                pixmap=_make_pixmap(120, 85, (30, 170, 90)),
            )
            doc.save(str(pdf_path))
            doc.close()

            result = pdf_slicer.process_uploaded_pdf(
                pdf_path, root / "crops", root / "outputs"
            )
            self.assertEqual(result["total_images"], 2)
            self.assertEqual(result["total_drawings"], 0)
            merged_img = min(
                (b for b in result["blocks"] if b["text"] == "[Image]"),
                key=lambda b: b["bbox"][0],
            )
            # Encloses left tile x0=50, right vector box x1=230, and label below y1>185.
            self.assertLessEqual(merged_img["bbox"][0], 50.0)
            self.assertGreaterEqual(merged_img["bbox"][2], 230.0)
            self.assertGreater(merged_img["bbox"][3], 185.0)

    def test_nonzero_cropbox_and_rotated_page_crop(self) -> None:
        for rotation in (90, 180, 270):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                pdf_path = root / f"cropbox_rot_{rotation}.pdf"
                doc = pymupdf.open()
                page = doc.new_page(width=600, height=800)
                page.insert_text((80, 100), "Rotated & Shifted Content", fontsize=14)
                page.insert_image(
                    pymupdf.Rect(100, 150, 260, 280),
                    pixmap=_make_pixmap(160, 130, (220, 80, 20)),
                )
                page.set_cropbox(pymupdf.Rect(36, 36, 560, 760))
                page.set_rotation(rotation)
                doc.save(str(pdf_path))
                doc.close()

                result = pdf_slicer.process_uploaded_pdf(
                    pdf_path, root / "crops", root / "outputs"
                )
                self.assertEqual(result["total_images"], 1)
                self.assertEqual(len(result["crop_paths"]), 1)
                crop_file = Path(result["crop_paths"][0])
                self.assertTrue(crop_file.exists())

                crop_pix = pymupdf.Pixmap(str(crop_file))
                orange_pixels = sum(
                    1
                    for y in range(crop_pix.height)
                    for x in range(crop_pix.width)
                    if crop_pix.pixel(x, y)[0] > 180 and crop_pix.pixel(x, y)[2] < 60
                )
                self.assertGreater(orange_pixels, 50_000)
                self.assertIsNotNone(result["heatmap_path"])
                self.assertTrue(Path(result["heatmap_path"]).exists())

    def test_stroke_width_horizontal_connectors_and_isolated_rules(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pdf_path = root / "connectors_and_rules.pdf"
            doc = pymupdf.open()
            page = doc.new_page(width=500, height=600)

            # Isolated horizontal divider rule 14pt above diagram -> must NOT merge.
            rule = page.new_shape()
            rule.draw_line((40, 86), (460, 86))
            rule.finish(color=(0.3, 0.3, 0.3), width=1.5)
            rule.commit()

            # Two boxes connected by a separate 0-height horizontal line with thick stroke.
            b1 = page.new_shape()
            b1.draw_rect(pymupdf.Rect(60, 100, 140, 160))
            b1.finish(color=(0, 0, 1), width=8)
            b1.commit()

            conn = page.new_shape()
            conn.draw_line((140, 130), (180, 130))
            conn.finish(color=(0, 0, 1), width=2)
            conn.commit()

            b2 = page.new_shape()
            b2.draw_rect(pymupdf.Rect(180, 100, 260, 160))
            b2.finish(color=(0, 0, 1), width=8)
            b2.commit()

            doc.save(str(pdf_path))
            doc.close()

            result = pdf_slicer.process_uploaded_pdf(
                pdf_path, root / "crops", root / "outputs"
            )
            self.assertEqual(result["total_drawings"], 1)
            draw_blk = next(b for b in result["blocks"] if b["text"] == "[Drawing]")
            # Includes 4pt half-stroke width on boxes, excludes full-width rule at x=40..460.
            self.assertLessEqual(draw_blk["bbox"][0], 56.0)
            self.assertGreater(draw_blk["bbox"][0], 45.0)
            self.assertGreaterEqual(draw_blk["bbox"][2], 264.0)
            self.assertLess(draw_blk["bbox"][2], 400.0)

            # Even with padding=0, outer thick stroke pixels must be captured.
            tight_crop = root / "tight_stroke.png"
            pdf_slicer.crop_block_to_image(
                pdf_path, 1, draw_blk["bbox"], tight_crop, dpi=72, padding=0.0
            )
            pix = pymupdf.Pixmap(str(tight_crop))
            blue_top = sum(
                1 for x in range(pix.width) if pix.pixel(x, 1)[2] > 180 and pix.pixel(x, 1)[0] < 60
            )
            self.assertGreater(blue_top, 50)

    def test_image_drawing_bridge_multiline_ticks_and_diagonal_padding(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pdf_path = root / "bridge_and_ticks.pdf"
            doc = pymupdf.open()
            page = doc.new_page(width=600, height=800)

            # Left image + connecting vector arrow + right image -> must merge into 1 image.
            page.insert_image(
                pymupdf.Rect(100, 120, 180, 200),
                pixmap=_make_pixmap(80, 80, (200, 40, 40)),
            )
            arrow = page.new_shape()
            arrow.draw_rect(pymupdf.Rect(178, 145, 224, 175))
            arrow.finish(color=(0, 0, 0), width=2)
            arrow.commit()
            page.insert_image(
                pymupdf.Rect(222, 120, 302, 200),
                pixmap=_make_pixmap(80, 80, (40, 150, 40)),
            )
            # Multi-line Y-axis ticks immediately to the left of the figure.
            page.insert_text((76, 134), "100\n50\n0", fontsize=10)
            # Diagonal unrelated corner text (top-left of figure).
            page.insert_text((40, 114), "CORNER", fontsize=10, color=(0, 0, 0))

            doc.save(str(pdf_path))
            doc.close()

            result = pdf_slicer.process_uploaded_pdf(
                pdf_path, root / "crops", root / "outputs"
            )
            self.assertEqual(result["total_images"], 1)
            self.assertEqual(result["total_drawings"], 0)
            img_blk = next(b for b in result["blocks"] if b["text"] == "[Image]")
            self.assertLess(img_blk["bbox"][0], 95.0)
            self.assertGreaterEqual(img_blk["bbox"][2], 302.0)

            crop_out = root / "diag_crop.png"
            pdf_slicer.crop_block_to_image(
                pdf_path, 1, [100, 120, 302, 200], crop_out, dpi=144
            )
            pix = pymupdf.Pixmap(str(crop_out))
            # Open top/bottom/right sides preserve full 12pt padding -> height = 80 + 24 = 104pt -> 208px at 144dpi.
            self.assertAlmostEqual(pix.height, 208, delta=3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
