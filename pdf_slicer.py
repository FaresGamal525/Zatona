"""PDF Engine module for Adaptive PDF Compiler.

Provides block extraction (with header/footer removal, table detection,
image/drawing detection, two-column ordering, and title-paragraph merging),
block cropping to PNG images, and error-rate heatmap rendering using PyMuPDF.
"""

from __future__ import annotations

import logging
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from statistics import median
from typing import Any

import pymupdf



logger = logging.getLogger(__name__)

if hasattr(pymupdf, "no_recommend_layout"):
    pymupdf.no_recommend_layout()

_OUTER_MARGIN_RATIO = 0.06
_EDGE_ZONE_RATIO = 0.10
_PAGE_NUM_RE = re.compile(
    r"^(?:page\s+\d+(?:\s*(?:/|of)\s*\d+)?|صفحة\s+\d+(?:\s*(?:من|/)\s*\d+)?|[-–—]?\s*\d{1,4}\s*[-–—]?|\d{1,4}\s*/\s*\d{1,4})$",
    re.IGNORECASE,
)
_CROP_PADDING_PT = 12.0
_NEIGHBOR_TEXT_CLEARANCE_PT = 2.0
_MIN_IMAGE_DIM_PT = 4.0
_MIN_IMAGE_SIZE_PT = 12.0
_MIN_IMAGE_AREA_PT = 144.0
_IMAGE_TILE_TOUCH_GAP_PT = 2.0
_IMAGE_MERGE_GAP_PT = 10.0
_MIN_TABLE_FIGURE_PT = 40.0
_MIN_DRAWING_ELEM_PT = 2.0
_MIN_DRAWING_CLUSTER_PT = 25.0
_DRAWING_MERGE_GAP_PT = 18.0
_MAX_STROKE_PAD_PT = 12.0
_COMPOSITE_VISUAL_GAP_PT = 10.0
_ATTACHED_LABEL_GAP_PT = 10.0
_MAX_ATTACHED_LABEL_LEN = 75
_MAX_TITLE_MERGE_GAP_PT = 28.0
_PAGE_BG_COVERAGE_RATIO = 0.85

UPLOADS_DIR = Path("storage/uploads")
CROPS_DIR = Path("storage/crops")
OUTPUTS_DIR = Path("storage/outputs")


class PDFExtractionError(Exception):
    """Raised when a PDF file cannot be opened or parsed."""


@dataclass
class _RawBlock:
    """Internal representation of a page block before final serialization."""

    page_num: int
    page_height: float
    page_width: float
    bbox: tuple[float, float, float, float]
    text: str
    kind: str  # "text", "table", "image", "drawing"
    font_size: float = 0.0
    is_bold: bool = False
    column: int = 0
    page_y0: float = 0.0


def extract_blocks(pdf_path: str | Path) -> tuple[int, list[dict[str, Any]]]:
    """Extract structured content blocks from every page of a PDF document.

    Page numbers in the returned data are 1-based (page 1 is the first page).
    Headers and footers are filtered out automatically. Tables, embedded
    images, vector drawings, two-column reading order, and title-paragraph
    merging are handled per page.

    Args:
        pdf_path: Path to the input PDF file (string or ``Path`` object).

    Returns:
        A tuple ``(total_pages, blocks)`` where:
            - ``total_pages`` is the number of pages in the PDF.
            - ``blocks`` is a list of dictionaries, each with the exact keys:
              ``{
                  "block_index": int,
                  "page_num": int,
                  "bbox": [x0, y0, x1, y1],
                  "text": str,
              }``

    Raises:
        TypeError: If ``pdf_path`` is not a ``str`` or ``Path``.
        ValueError: If ``pdf_path`` is empty, not a ``.pdf`` file, or has 0 pages.
        FileNotFoundError: If the PDF file does not exist.
        IsADirectoryError: If ``pdf_path`` points to a directory.
        PermissionError: If the PDF is password-protected / encrypted.
        PDFExtractionError: If PyMuPDF fails to open or read the PDF file.
    """
    total_pages, merged_items = _extract_raw_blocks(pdf_path)
    return total_pages, _serialize_blocks(merged_items)


def _extract_raw_blocks(pdf_path: str | Path) -> tuple[int, list[_RawBlock]]:
    """Internal extraction pipeline returning total_pages and ordered/merged _RawBlock items."""
    path = _validate_pdf_path(pdf_path)

    try:
        with pymupdf.open(path) as doc:
            _ensure_readable_doc(doc, path)
            total_pages = len(doc)
            raw_items = _collect_all_pages(doc, path)
    except (PermissionError, ValueError, PDFExtractionError):
        raise
    except (pymupdf.FileDataError, RuntimeError, OSError) as exc:
        raise PDFExtractionError(
            f"Failed to open or read PDF file '{path}': {exc}"
        ) from exc

    repeated_edges = _find_repeated_edge_texts(raw_items, total_pages)
    body_font_size = _estimate_body_font_size(raw_items)

    merged_items: list[_RawBlock] = []
    for page_items in _group_by_page(raw_items, repeated_edges):
        ordered = _order_page_blocks(page_items)
        for item in _merge_titles_with_paragraphs(ordered, body_font_size):
            x0, y0, x1, y1 = (round(v, 2) for v in item.bbox)
            if x1 <= x0 or y1 <= y0:
                continue
            merged_items.append(item)

    return total_pages, merged_items


def _serialize_blocks(items: list[_RawBlock]) -> list[dict[str, Any]]:
    """Serialize internal _RawBlock items into the public 4-key block contract."""
    return [
        {
            "block_index": idx,
            "page_num": item.page_num,
            "bbox": [
                round(item.bbox[0], 2),
                round(item.bbox[1], 2),
                round(item.bbox[2], 2),
                round(item.bbox[3], 2),
            ],
            "text": item.text,
        }
        for idx, item in enumerate(items)
    ]


def crop_block_to_image(
    pdf_path: str | Path,
    page_num: int,
    bbox: Sequence[float],
    output_path: str | Path,
    dpi: int = 200,
    padding: float = _CROP_PADDING_PT,
    smart_padding: bool = True,
) -> str:
    """Crop a region from a PDF page with safe margin-aware padding and save it as an image.

    Args:
        pdf_path: Path to the source PDF file.
        page_num: 1-based page number to crop from.
        bbox: Bounding box ``[x0, y0, x1, y1]`` in PDF point coordinates.
        output_path: Destination image path (e.g. ``storage/crops/block_0.png``).
        dpi: Output resolution in dots per inch (default ``200``).
        padding: Base outward padding in PDF points (default ``12.0``).
        smart_padding: When True, avoid expanding padding into unrelated adjacent
            text blocks outside ``bbox``.

    Returns:
        String path to the saved image file.

    Raises:
        TypeError: If arguments have invalid types.
        ValueError: If ``page_num``, ``bbox``, ``dpi``, ``padding``, or ``output_path`` is invalid.
        FileNotFoundError: If ``pdf_path`` does not exist.
        IsADirectoryError: If ``pdf_path`` or ``output_path`` is a directory.
        PermissionError: If the PDF is password-protected.
        PDFExtractionError: If PyMuPDF fails to open or render the page.
    """
    path = _validate_pdf_path(pdf_path)
    validated_bbox = _validate_bbox(bbox)
    out_path = _validate_output_path(output_path)
    _validate_positive_dpi(dpi)
    pad_pt = _validate_non_negative_padding(padding)

    try:
        with pymupdf.open(path) as doc:
            _ensure_readable_doc(doc, path)
            page = _get_page_1_based(doc, page_num, path)
            page_rect = page.rect

            clamped_target = _clamp_bbox_to_page(validated_bbox, page_rect)
            if clamped_target is None:
                raise ValueError(
                    f"Crop rectangle {validated_bbox} lies outside page {page_num} bounds."
                )

            clip_rect = _compute_safe_clip_rect(
                page=page,
                target_bbox=clamped_target,
                page_rect=page_rect,
                padding=pad_pt,
                smart_padding=smart_padding,
            )
            if clip_rect.is_empty or clip_rect.width <= 0 or clip_rect.height <= 0:
                raise ValueError(
                    f"Crop rectangle {validated_bbox} lies outside page {page_num} bounds."
                )

            pixmap = page.get_pixmap(dpi=dpi, clip=clip_rect, alpha=False)
            pixmap.save(str(out_path))
    except (PermissionError, ValueError, TypeError, PDFExtractionError):
        raise
    except (pymupdf.FileDataError, RuntimeError, OSError) as exc:
        raise PDFExtractionError(
            f"Failed to crop page {page_num} of '{path}': {exc}"
        ) from exc

    return str(out_path)


def render_heatmap(
    pdf_path: str | Path,
    page_num: int,
    regions: Sequence[dict[str, Any]],
    output_path: str | Path,
    dpi: int = 150,
) -> str:
    """Render an error-rate heatmap overlay onto a PDF page and save as an image.

    Each region dictionary must contain ``"bbox"`` (``[x0, y0, x1, y1]``) and
    ``"error_rate"`` (a float in ``[0.0, 1.0]``). Higher error rates are drawn
    with warmer/redder colors and stronger opacity while keeping underlying
    content readable.

    Args:
        pdf_path: Path to the source PDF file.
        page_num: 1-based page number to render.
        regions: Sequence of dicts ``{"bbox": [x0, y0, x1, y1], "error_rate": float}``.
        output_path: Destination image path.
        dpi: Output resolution in dots per inch (default ``150``).

    Returns:
        String path to the saved heatmap image.

    Raises:
        TypeError: If arguments or region items have invalid types.
        ValueError: If ``page_num``, ``regions``, ``dpi``, or ``output_path`` is invalid.
        FileNotFoundError: If ``pdf_path`` does not exist.
        IsADirectoryError: If ``pdf_path`` or ``output_path`` is a directory.
        PermissionError: If the PDF is password-protected.
        PDFExtractionError: If PyMuPDF fails to open or render the page.
    """
    path = _validate_pdf_path(pdf_path)
    validated_regions = _validate_regions(regions)
    out_path = _validate_output_path(output_path)
    _validate_positive_dpi(dpi)

    try:
        with pymupdf.open(path) as doc:
            _ensure_readable_doc(doc, path)
            page = _get_page_1_based(doc, page_num, path)
            page_rect = page.rect

            for bbox, error_rate in validated_regions:
                rect = pymupdf.Rect(bbox) & page_rect
                if rect.is_empty or rect.width <= 0 or rect.height <= 0:
                    continue

                color, fill_opacity = _error_rate_style(error_rate)
                page.draw_rect(
                    rect,
                    color=color,
                    fill=color,
                    width=1.5,
                    fill_opacity=fill_opacity,
                    stroke_opacity=0.85,
                    overlay=True,
                )

            pixmap = page.get_pixmap(dpi=dpi)
            pixmap.save(str(out_path))
    except (PermissionError, ValueError, TypeError, PDFExtractionError):
        raise
    except (pymupdf.FileDataError, RuntimeError, OSError) as exc:
        raise PDFExtractionError(
            f"Failed to render heatmap for page {page_num} of '{path}': {exc}"
        ) from exc

    return str(out_path)


def _ensure_readable_doc(doc: pymupdf.Document, path: Path) -> None:
    """Ensure the opened PDF is unencrypted and has at least one page."""
    if doc.needs_pass:
        raise PermissionError(
            f"PDF file '{path}' is password-protected and cannot be read without authentication."
        )
    if len(doc) == 0:
        raise ValueError(f"PDF file '{path}' contains no pages.")


def _get_page_1_based(
    doc: pymupdf.Document, page_num: int, path: Path
) -> pymupdf.Page:
    """Validate a 1-based page number and return the corresponding PyMuPDF Page."""
    if isinstance(page_num, bool) or not isinstance(page_num, int):
        raise TypeError(
            f"page_num must be an int, got {type(page_num).__name__}."
        )
    total_pages = len(doc)
    if page_num < 1 or page_num > total_pages:
        raise ValueError(
            f"page_num {page_num} is out of range for '{path}' (1..{total_pages})."
        )
    return doc[page_num - 1]


def _collect_all_pages(doc: pymupdf.Document, path: Path) -> list[_RawBlock]:
    """Extract tables, text blocks, embedded images, and drawings per page."""
    all_items: list[_RawBlock] = []

    for page_idx, page in enumerate(doc):
        page_num = page_idx + 1
        page_height = float(page.rect.height)
        page_width = float(page.rect.width)

        try:
            table_blocks = _extract_table_blocks(page, page_num, page_height, page_width)
            table_bboxes = [tb.bbox for tb in table_blocks]

            text_blocks = _extract_text_blocks(
                page, page_num, page_height, page_width, table_bboxes
            )
            image_blocks = _extract_image_blocks(
                page, page_num, page_height, page_width, table_bboxes
            )
            drawing_blocks = _extract_drawing_blocks(
                page,
                page_num,
                page_height,
                page_width,
                table_bboxes,
                [(tb.bbox, tb.text) for tb in text_blocks],
            )
            image_blocks, drawing_blocks = _merge_composite_visual_blocks(
                image_blocks,
                drawing_blocks,
                text_blocks,
                page.rect,
            )
        except Exception as exc:
            raise PDFExtractionError(
                f"Failed to extract blocks from page {page_num} of '{path}': {exc}"
            ) from exc

        all_items.extend(table_blocks)
        all_items.extend(text_blocks)
        all_items.extend(image_blocks)
        all_items.extend(drawing_blocks)
        page_y0 = float(page.rect.y0)
        for item in (table_blocks + text_blocks + image_blocks + drawing_blocks):
            item.page_y0 = page_y0

    return all_items


def _extract_table_blocks(
    page: pymupdf.Page,
    page_num: int,
    page_height: float,
    page_width: float,
) -> list[_RawBlock]:
    """Extract multi-row/multi-column tables via PyMuPDF's find_tables."""
    tables_out: list[_RawBlock] = []
    orig_cropbox = page.cropbox
    orig_rotation = page.rotation
    rot_matrix = page.rotation_matrix
    display_rect = page.rect

    try:
        # PyMuPDF's find_tables() resets CropBox to MediaBox on rotated pages and
        # may miss rotated tables; normalize rotation temporarily and map back.
        if orig_rotation != 0:
            page.set_rotation(0)
            page.set_cropbox(orig_cropbox)
        finder = page.find_tables()
        extracted_tables = list(finder.tables)
    finally:
        if orig_rotation != 0:
            page.set_rotation(orig_rotation)
        if page.cropbox != orig_cropbox:
            page.set_cropbox(orig_cropbox)

    for table in extracted_tables:
        if table.row_count < 2 or table.col_count < 2:
            continue

        raw_coords = tuple(float(v) for v in table.bbox)
        transformed = _transform_bbox(
            (raw_coords[0], raw_coords[1], raw_coords[2], raw_coords[3]),
            rot_matrix,
        )
        clamped = _clamp_bbox_to_page(transformed, display_rect)
        if clamped is None:
            continue
        x0, y0, x1, y1 = clamped

        rows = table.extract()
        formatted_rows: list[str] = []
        for row in rows:
            cells = [" ".join((cell or "").split()) for cell in row]
            if any(cells):
                formatted_rows.append(" | ".join(cells))

        text = "\n".join(formatted_rows).strip()
        if not text:
            continue

        tables_out.append(
            _RawBlock(
                page_num=page_num,
                page_height=page_height,
                page_width=page_width,
                bbox=(x0, y0, x1, y1),
                text=text,
                kind="table",
            )
        )

    return tables_out


def _extract_text_blocks(
    page: pymupdf.Page,
    page_num: int,
    page_height: float,
    page_width: float,
    table_bboxes: list[tuple[float, float, float, float]],
) -> list[_RawBlock]:
    """Extract text blocks with dominant font size and bold metadata."""
    text_out: list[_RawBlock] = []
    page_dict = page.get_text("dict", sort=True)
    rot_matrix = page.rotation_matrix

    for block in page_dict.get("blocks", []):
        if block.get("type") != 0:
            continue

        raw_bbox = tuple(float(v) for v in block["bbox"])
        transformed = _transform_bbox(
            (raw_bbox[0], raw_bbox[1], raw_bbox[2], raw_bbox[3]),
            rot_matrix,
        )
        bbox = _clamp_bbox_to_page(transformed, page.rect)
        if bbox is None:
            continue

        if any(_overlap_ratio(bbox, tb) >= 0.5 for tb in table_bboxes):
            continue

        text, font_size, is_bold = _summarize_text_block(block)
        if not text:
            continue

        text_out.append(
            _RawBlock(
                page_num=page_num,
                page_height=page_height,
                page_width=page_width,
                bbox=bbox,
                text=text,
                kind="text",
                font_size=font_size,
                is_bold=is_bold,
            )
        )

    return text_out


def _summarize_text_block(block: dict[str, Any]) -> tuple[str, float, bool]:
    """Collect cleaned text, dominant font size, and bold flag from a dict block."""
    line_texts: list[str] = []
    weighted_sizes: Counter[float] = Counter()
    bold_chars = 0
    total_chars = 0

    for line in block.get("lines", []):
        span_parts: list[str] = []
        for span in line.get("spans", []):
            span_text = span.get("text", "")
            span_parts.append(span_text)
            char_count = len(span_text.strip())
            if char_count > 0:
                size = round(float(span.get("size", 0.0)), 1)
                weighted_sizes[size] += char_count
                total_chars += char_count
                if int(span.get("flags", 0)) & 16:
                    bold_chars += char_count

        line_str = "".join(span_parts).strip()
        if line_str:
            line_texts.append(line_str)

    full_text = "\n".join(line_texts).strip()
    dominant_size = (
        weighted_sizes.most_common(1)[0][0] if weighted_sizes else 0.0
    )
    is_bold = total_chars > 0 and (bold_chars / total_chars) >= 0.6
    return full_text, dominant_size, is_bold


def _extract_image_blocks(
    page: pymupdf.Page,
    page_num: int,
    page_height: float,
    page_width: float,
    table_bboxes: list[tuple[float, float, float, float]],
) -> list[_RawBlock]:
    """Extract all non-microscopic embedded raster images on the page without duplicates."""
    images_out: list[_RawBlock] = []
    seen_bboxes: list[tuple[float, float, float, float]] = []
    seen_xref_boxes: set[tuple[int, tuple[float, float, float, float]]] = set()
    rot_matrix = page.rotation_matrix

    candidates: list[tuple[int, tuple[float, float, float, float]]] = []
    for info in page.get_image_info(xrefs=True):
        raw_bbox = info.get("bbox")
        if not raw_bbox:
            continue
        xref = int(info.get("xref") or 0)
        coords = (
            float(raw_bbox[0]),
            float(raw_bbox[1]),
            float(raw_bbox[2]),
            float(raw_bbox[3]),
        )
        candidates.append((xref, coords))

    page_images = page.get_images(full=True)
    smask_xrefs = {int(img[1]) for img in page_images if int(img[1]) > 0}
    for img in page_images:
        xref = int(img[0])
        if xref in smask_xrefs:
            continue
        for rect in page.get_image_rects(xref):
            candidates.append(
                (xref, (float(rect.x0), float(rect.y0), float(rect.x1), float(rect.y1)))
            )

    for xref, raw_coords in candidates:
        transformed = _transform_bbox(raw_coords, rot_matrix)
        bbox = _clamp_bbox_to_page(transformed, page.rect)
        if bbox is None:
            continue

        width = bbox[2] - bbox[0]
        height = bbox[3] - bbox[1]
        if width < 1.0 or height < 1.0:
            continue

        rounded_key = (
            xref,
            (round(bbox[0], 1), round(bbox[1], 1), round(bbox[2], 1), round(bbox[3], 1)),
        )
        if xref > 0 and rounded_key in seen_xref_boxes:
            continue
        if any(_bbox_iou(bbox, sb) >= 0.85 for sb in seen_bboxes):
            continue

        if xref > 0:
            seen_xref_boxes.add(rounded_key)
        seen_bboxes.append(bbox)

    if not seen_bboxes:
        return []

    # Merge touching/sliced raster strips before filtering tiny standalone icons.
    tile_clusters = _cluster_rects(seen_bboxes, _IMAGE_TILE_TOUCH_GAP_PT)
    significant_rects: list[tuple[float, float, float, float]] = []
    for tile_bbox, _ in tile_clusters:
        clamped = _clamp_bbox_to_page(tile_bbox, page.rect)
        if clamped is None:
            continue
        width = clamped[2] - clamped[0]
        height = clamped[3] - clamped[1]
        if width < _MIN_IMAGE_DIM_PT or height < _MIN_IMAGE_DIM_PT:
            continue
        if (width < _MIN_IMAGE_SIZE_PT and height < _MIN_IMAGE_SIZE_PT) or (
            width * height < _MIN_IMAGE_AREA_PT
        ):
            continue
        # Only skip tiny icon-sized images inside tables; keep real figures.
        if (
            width < _MIN_TABLE_FIGURE_PT
            and height < _MIN_TABLE_FIGURE_PT
            and any(_overlap_ratio(clamped, tb) >= 0.5 for tb in table_bboxes)
        ):
            continue
        significant_rects.append(clamped)

    if not significant_rects:
        return []

    merged_image_clusters = _cluster_rects(significant_rects, _IMAGE_MERGE_GAP_PT)
    for merged_bbox, _ in merged_image_clusters:
        clamped_bbox = _clamp_bbox_to_page(merged_bbox, page.rect)
        if clamped_bbox is None:
            continue
        images_out.append(
            _RawBlock(
                page_num=page_num,
                page_height=page_height,
                page_width=page_width,
                bbox=clamped_bbox,
                text="[Image]",
                kind="image",
            )
        )

    return images_out


def _extract_drawing_blocks(
    page: pymupdf.Page,
    page_num: int,
    page_height: float,
    page_width: float,
    table_bboxes: list[tuple[float, float, float, float]],
    text_items: list[tuple[tuple[float, float, float, float], str]],
) -> list[_RawBlock]:
    """Cluster standalone vector drawings into diagram blocks, ignoring rules/boxes."""
    candidate_rects: list[tuple[float, float, float, float]] = []
    spanning_rules: list[tuple[float, float, float, float]] = []
    expanded_tables = [_expand_bbox(tb, 4.0) for tb in table_bboxes]
    page_rect = page.rect
    rot_matrix = page.rotation_matrix
    text_bboxes = [tb for tb, _ in text_items]
    dense_text_bboxes = [tb for tb, txt in text_items if len(txt) > 50]
    very_dense_text_bboxes = [tb for tb, txt in text_items if len(txt) > 120]

    for drawing in page.get_drawings():
        rect = drawing.get("rect")
        if rect is None:
            continue

        raw_bbox = (float(rect.x0), float(rect.y0), float(rect.x1), float(rect.y1))
        # PyMuPDF drawing["rect"] follows the path centerline; expand stroked paths
        # by half stroke width (min 0.5pt) so borders and 0-height/width lines survive.
        if drawing.get("color") is not None:
            stroke_w = float(drawing.get("width") or 0.0)
            half_stroke = min(max(stroke_w / 2.0, 0.5), _MAX_STROKE_PAD_PT)
            raw_bbox = _expand_bbox(raw_bbox, half_stroke)

        transformed = _transform_bbox(raw_bbox, rot_matrix)
        items = drawing.get("items", [])

        # Skip full-page background fills/borders (including rounded frames).
        if (
            len(items) <= 16
            and (transformed[2] - transformed[0]) >= page_width * _PAGE_BG_COVERAGE_RATIO
            and (transformed[3] - transformed[1]) >= page_height * _PAGE_BG_COVERAGE_RATIO
        ):
            continue

        # Clamp drawings that slightly overflow the page edge, and drop off-page ones.
        bbox = _clamp_bbox_to_page(transformed, page_rect)
        if bbox is None:
            continue

        width = bbox[2] - bbox[0]
        height = bbox[3] - bbox[1]
        if width < _MIN_DRAWING_ELEM_PT and height < _MIN_DRAWING_ELEM_PT:
            continue

        if any(_overlap_ratio(bbox, tb) >= 0.5 for tb in expanded_tables):
            continue

        # Ignore inline code highlights/pills, underlines, and shaded text boxes.
        if height <= 28.0 and any(_overlap_ratio(bbox, tb) >= 0.7 for tb in text_bboxes):
            continue

        is_fill_only = drawing.get("fill") is not None and drawing.get("color") is None
        if is_fill_only and len(items) <= 20 and any(
            _overlap_ratio(tb, bbox) >= 0.5 for tb in dense_text_bboxes
        ):
            continue
        if len(items) <= 4 and any(
            _overlap_ratio(tb, bbox) >= 0.5 for tb in very_dense_text_bboxes
        ):
            continue

        is_spanning_rule = len(items) <= 2 and (
            (height <= 4.0 and width >= page_width * 0.65)
            or (width <= 4.0 and height >= page_height * 0.65)
        )
        if is_spanning_rule:
            spanning_rules.append(bbox)
        else:
            candidate_rects.append(bbox)

    # Keep page-spanning rules only if they directly touch/connect to another drawing
    # element (e.g., a wide chart axis), avoiding isolated header/footer divider rules.
    for rule_bbox in spanning_rules:
        if any(_rects_near(rule_bbox, other, 4.0) for other in candidate_rects):
            candidate_rects.append(rule_bbox)

    if not candidate_rects:
        return []

    clusters = _cluster_rects(candidate_rects, _DRAWING_MERGE_GAP_PT)
    drawings_out: list[_RawBlock] = []
    for bbox, count in clusters:
        width = bbox[2] - bbox[0]
        height = bbox[3] - bbox[1]
        if width < _MIN_DRAWING_CLUSTER_PT or height < _MIN_DRAWING_CLUSTER_PT:
            continue
        if (
            count <= 3
            and width >= page_width * _PAGE_BG_COVERAGE_RATIO
            and height >= page_height * _PAGE_BG_COVERAGE_RATIO
        ):
            continue
        if any(
            _overlap_ratio(bbox, tb) >= 0.3 or _overlap_ratio(tb, bbox) >= 0.3
            for tb in expanded_tables
        ):
            continue
        if count < 4 and any(_overlap_ratio(bbox, tb) >= 0.5 for tb in dense_text_bboxes):
            continue
        if count < 3 and any(_overlap_ratio(tb, bbox) >= 0.4 for tb in dense_text_bboxes):
            continue

        drawings_out.append(
            _RawBlock(
                page_num=page_num,
                page_height=page_height,
                page_width=page_width,
                bbox=bbox,
                text="[Drawing]",
                kind="drawing",
            )
        )

    return drawings_out


def _merge_composite_visual_blocks(
    image_blocks: list[_RawBlock],
    drawing_blocks: list[_RawBlock],
    text_blocks: list[_RawBlock],
    page_rect: pymupdf.Rect,
) -> tuple[list[_RawBlock], list[_RawBlock]]:
    """Merge overlapping/adjacent image+drawing figures and attach diagram/axis labels."""
    visual_pool: list[_RawBlock] = [*image_blocks, *drawing_blocks]
    if not visual_pool:
        return [], []

    # Connected-component merge across both images and drawings so an intermediate
    # drawing bridges adjacent images into a single unified figure.
    merged_visuals: list[_RawBlock] = []
    while visual_pool:
        seed = visual_pool.pop(0)
        cur_bbox = seed.bbox
        has_image = seed.kind == "image"
        changed = True
        while changed:
            changed = False
            remaining: list[_RawBlock] = []
            for other in visual_pool:
                if _rects_near(cur_bbox, other.bbox, _COMPOSITE_VISUAL_GAP_PT):
                    cur_bbox = _union_bbox(cur_bbox, other.bbox)
                    has_image = has_image or (other.kind == "image")
                    changed = True
                else:
                    remaining.append(other)
            visual_pool = remaining

        clamped = _clamp_bbox_to_page(cur_bbox, page_rect) or cur_bbox
        merged_visuals.append(
            _RawBlock(
                page_num=seed.page_num,
                page_height=seed.page_height,
                page_width=seed.page_width,
                bbox=clamped,
                text="[Image]" if has_image else "[Drawing]",
                kind="image" if has_image else "drawing",
                page_y0=seed.page_y0,
            )
        )

    body_sizes = [
        tb.font_size for tb in text_blocks if tb.font_size > 0 and len(tb.text.strip()) > 30
    ]
    page_body_size = float(median(body_sizes)) if body_sizes else 12.0

    def _is_attachable_label(
        tb: _RawBlock, cur_bbox: tuple[float, float, float, float]
    ) -> bool:
        txt = tb.text.strip()
        if not txt or len(txt) > _MAX_ATTACHED_LABEL_LEN:
            return False

        lines = [ln.strip() for ln in txt.splitlines() if ln.strip()]
        newline_count = len(lines) - 1
        max_line_len = max((len(ln) for ln in lines), default=0)
        is_tick_column = newline_count >= 1 and newline_count <= 12 and max_line_len <= 18
        if newline_count > 1 and not is_tick_column:
            return False

        lower = txt.lower()
        is_caption = lower.startswith(
            ("fig", "figure", "chart", "diagram", "graph", "source:", "note:", "شكل", "رسم")
        )
        overlaps_vis = _overlap_ratio(tb.bbox, cur_bbox) > 0.0

        if not overlaps_vis and not is_caption:
            if txt.endswith((".", "!", "?", "؟")):
                return False
            if tb.is_bold and (
                len(txt) > 30 or (tb.font_size >= page_body_size + 2.0 and tb.font_size > 0)
            ):
                return False

        if not _rects_near(cur_bbox, tb.bbox, _ATTACHED_LABEL_GAP_PT):
            return False

        horiz_overlap = min(cur_bbox[2], tb.bbox[2]) - max(cur_bbox[0], tb.bbox[0])
        vert_overlap = min(cur_bbox[3], tb.bbox[3]) - max(cur_bbox[1], tb.bbox[1])
        if not (horiz_overlap > 0 or vert_overlap > 0 or overlaps_vis):
            return False

        if not overlaps_vis and not is_caption and not is_tick_column:
            # Require closer proximity for medium-length non-caption labels.
            if not _rects_near(cur_bbox, tb.bbox, 6.0) and len(txt) > 35:
                return False

        return True

    enriched_images: list[_RawBlock] = []
    enriched_drawings: list[_RawBlock] = []
    for vis in merged_visuals:
        cur_bbox = vis.bbox
        attached_indices: set[int] = set()
        changed = True
        while changed:
            changed = False
            for idx, tb in enumerate(text_blocks):
                if idx in attached_indices:
                    continue
                if _is_attachable_label(tb, cur_bbox):
                    cur_bbox = _union_bbox(cur_bbox, tb.bbox)
                    attached_indices.add(idx)
                    changed = True

        clamped = _clamp_bbox_to_page(cur_bbox, page_rect) or cur_bbox
        enriched_block = _RawBlock(
            page_num=vis.page_num,
            page_height=vis.page_height,
            page_width=vis.page_width,
            bbox=clamped,
            text=vis.text,
            kind=vis.kind,
            page_y0=vis.page_y0,
        )
        if vis.kind == "image":
            enriched_images.append(enriched_block)
        else:
            enriched_drawings.append(enriched_block)

    return enriched_images, enriched_drawings


def _compute_safe_clip_rect(
    page: pymupdf.Page,
    target_bbox: tuple[float, float, float, float],
    page_rect: pymupdf.Rect,
    padding: float,
    smart_padding: bool,
) -> pymupdf.Rect:
    """Compute a padded clip Rect within page bounds, avoiding external text lines."""
    x0, y0, x1, y1 = target_bbox
    pad_left = padding
    pad_top = padding
    pad_right = padding
    pad_bottom = padding

    if smart_padding and padding > 0.0:
        text_boxes = _get_external_text_bboxes(page, target_bbox)

        # Pass 1: Constrain sides directly facing adjacent external text lines.
        for tx0, ty0, tx1, ty1 in text_boxes:
            direct_horiz = min(x1, tx1) > max(x0, tx0)
            direct_vert = min(y1, ty1) > max(y0, ty0)
            center_x = (tx0 + tx1) / 2.0
            center_y = (ty0 + ty1) / 2.0

            if direct_horiz:
                if ty1 <= y0 and (y0 - ty1) < pad_top + _NEIGHBOR_TEXT_CLEARANCE_PT:
                    pad_top = min(
                        pad_top, max(0.0, (y0 - ty1) - _NEIGHBOR_TEXT_CLEARANCE_PT)
                    )
                elif ty1 > y0 and center_y < y0:
                    pad_top = 0.0
                if ty0 >= y1 and (ty0 - y1) < pad_bottom + _NEIGHBOR_TEXT_CLEARANCE_PT:
                    pad_bottom = min(
                        pad_bottom, max(0.0, (ty0 - y1) - _NEIGHBOR_TEXT_CLEARANCE_PT)
                    )
                elif ty0 < y1 and center_y > y1:
                    pad_bottom = 0.0

            if direct_vert:
                if tx1 <= x0 and (x0 - tx1) < pad_left + _NEIGHBOR_TEXT_CLEARANCE_PT:
                    pad_left = min(
                        pad_left, max(0.0, (x0 - tx1) - _NEIGHBOR_TEXT_CLEARANCE_PT)
                    )
                elif tx1 > x0 and center_x < x0:
                    pad_left = 0.0
                if tx0 >= x1 and (tx0 - x1) < pad_right + _NEIGHBOR_TEXT_CLEARANCE_PT:
                    pad_right = min(
                        pad_right, max(0.0, (tx0 - x1) - _NEIGHBOR_TEXT_CLEARANCE_PT)
                    )
                elif tx0 < x1 and center_x > x1:
                    pad_right = 0.0

        # Pass 2: Resolve any remaining diagonal corner intersections with minimal trim.
        for tx0, ty0, tx1, ty1 in text_boxes:
            cur_x0 = x0 - pad_left
            cur_y0 = y0 - pad_top
            cur_x1 = x1 + pad_right
            cur_y1 = y1 + pad_bottom
            if not (
                min(cur_x1, tx1) > max(cur_x0, tx0)
                and min(cur_y1, ty1) > max(cur_y0, ty0)
            ):
                continue

            options: list[tuple[float, str, float]] = []
            if tx1 <= x0:
                new_p = max(0.0, (x0 - tx1) - _NEIGHBOR_TEXT_CLEARANCE_PT)
                options.append((pad_left - new_p, "left", new_p))
            elif tx0 >= x1:
                new_p = max(0.0, (tx0 - x1) - _NEIGHBOR_TEXT_CLEARANCE_PT)
                options.append((pad_right - new_p, "right", new_p))

            if ty1 <= y0:
                new_p = max(0.0, (y0 - ty1) - _NEIGHBOR_TEXT_CLEARANCE_PT)
                options.append((pad_top - new_p, "top", new_p))
            elif ty0 >= y1:
                new_p = max(0.0, (ty0 - y1) - _NEIGHBOR_TEXT_CLEARANCE_PT)
                options.append((pad_bottom - new_p, "bottom", new_p))

            if options:
                _, side, new_p = min(options, key=lambda opt: opt[0])
                if side == "left":
                    pad_left = min(pad_left, new_p)
                elif side == "right":
                    pad_right = min(pad_right, new_p)
                elif side == "top":
                    pad_top = min(pad_top, new_p)
                else:
                    pad_bottom = min(pad_bottom, new_p)

    return pymupdf.Rect(
        max(float(page_rect.x0), x0 - pad_left),
        max(float(page_rect.y0), y0 - pad_top),
        min(float(page_rect.x1), x1 + pad_right),
        min(float(page_rect.y1), y1 + pad_bottom),
    )


def _get_external_text_bboxes(
    page: pymupdf.Page,
    target_bbox: tuple[float, float, float, float],
) -> list[tuple[float, float, float, float]]:
    """Return text line bboxes on ``page`` that lie outside ``target_bbox``."""
    external: list[tuple[float, float, float, float]] = []
    page_dict = page.get_text("dict", sort=False)
    rot_matrix = page.rotation_matrix
    for block in page_dict.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            raw = line.get("bbox")
            if not raw or len(raw) != 4:
                continue
            line_text = "".join(
                span.get("text", "") for span in line.get("spans", [])
            ).strip()
            if not line_text:
                continue
            lb = _transform_bbox(
                (float(raw[0]), float(raw[1]), float(raw[2]), float(raw[3])),
                rot_matrix,
            )
            if lb[2] <= lb[0] or lb[3] <= lb[1]:
                continue
            if _overlap_ratio(lb, target_bbox) >= 0.2:
                continue
            external.append(lb)
    return external


def _transform_bbox(
    bbox: tuple[float, float, float, float],
    matrix: pymupdf.Matrix,
) -> tuple[float, float, float, float]:
    """Transform a bounding box by ``matrix`` (e.g. ``page.rotation_matrix``)."""
    rect = (pymupdf.Rect(bbox) * matrix).normalize()
    return (float(rect.x0), float(rect.y0), float(rect.x1), float(rect.y1))


def _clamp_bbox_to_page(
    bbox: tuple[float, float, float, float],
    page_rect: pymupdf.Rect,
) -> tuple[float, float, float, float] | None:
    """Clamp a bounding box inside page bounds, returning None if off-page or empty."""
    x0 = max(float(page_rect.x0), bbox[0])
    y0 = max(float(page_rect.y0), bbox[1])
    x1 = min(float(page_rect.x1), bbox[2])
    y1 = min(float(page_rect.y1), bbox[3])
    if x1 <= x0 or y1 <= y0:
        return None
    return (x0, y0, x1, y1)


def _expand_bbox(
    bbox: tuple[float, float, float, float], pad: float
) -> tuple[float, float, float, float]:
    """Expand a bounding box outward by ``pad`` points on all four sides."""
    return (bbox[0] - pad, bbox[1] - pad, bbox[2] + pad, bbox[3] + pad)


def _cluster_rects(
    rects: list[tuple[float, float, float, float]],
    gap: float,
) -> list[tuple[tuple[float, float, float, float], int]]:
    """Merge nearby or overlapping bounding boxes into connected clusters."""
    pending = [(r, 1) for r in rects]
    merged = True

    while merged:
        merged = False
        next_pass: list[tuple[tuple[float, float, float, float], int]] = []
        while pending:
            cur_rect, cur_count = pending.pop(0)
            i = 0
            while i < len(pending):
                other_rect, other_count = pending[i]
                if _rects_near(cur_rect, other_rect, gap):
                    cur_rect = _union_bbox(cur_rect, other_rect)
                    cur_count += other_count
                    pending.pop(i)
                    merged = True
                else:
                    i += 1
            next_pass.append((cur_rect, cur_count))
        pending = next_pass

    return pending


def _rects_near(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
    gap: float,
) -> bool:
    """Return True if two rectangles overlap or are within ``gap`` points."""
    return not (
        a[2] + gap < b[0]
        or b[2] + gap < a[0]
        or a[3] + gap < b[1]
        or b[3] + gap < a[1]
    )


def _overlap_ratio(
    inner: tuple[float, float, float, float],
    outer: tuple[float, float, float, float],
) -> float:
    """Return fraction of ``inner`` area covered by ``outer``."""
    ix0 = max(inner[0], outer[0])
    iy0 = max(inner[1], outer[1])
    ix1 = min(inner[2], outer[2])
    iy1 = min(inner[3], outer[3])
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0

    inter_area = (ix1 - ix0) * (iy1 - iy0)
    inner_area = (inner[2] - inner[0]) * (inner[3] - inner[1])
    return inter_area / inner_area if inner_area > 0 else 0.0


def _bbox_iou(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
) -> float:
    """Return Intersection-over-Union between two bounding boxes."""
    ix0 = max(a[0], b[0])
    iy0 = max(a[1], b[1])
    ix1 = min(a[2], b[2])
    iy1 = min(a[3], b[3])
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0

    inter_area = (ix1 - ix0) * (iy1 - iy0)
    area_a = (a[2] - a[0]) * (a[3] - a[1])
    area_b = (b[2] - b[0]) * (b[3] - b[1])
    union_area = area_a + area_b - inter_area
    return inter_area / union_area if union_area > 0 else 0.0


def _union_bbox(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
) -> tuple[float, float, float, float]:
    """Return the bounding box enclosing both ``a`` and ``b``."""
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def _find_repeated_edge_texts(
    raw_items: list[_RawBlock],
    total_pages: int,
) -> set[tuple[str, str]]:
    """Identify (zone, normalized_text) repeating in top/bottom margins across pages."""
    if total_pages < 2:
        return set()

    page_edge_entries: dict[int, set[tuple[str, str]]] = {}
    for item in raw_items:
        if item.kind != "text" or item.page_height <= 0:
            continue
        _, y0, _, y1 = item.bbox
        zone = _edge_zone_name(y0, y1, item.page_height, _EDGE_ZONE_RATIO, item.page_y0)
        if zone is not None:
            page_edge_entries.setdefault(item.page_num, set()).add(
                (zone, _normalize_edge_text(item.text))
            )

    counts: Counter[tuple[str, str]] = Counter()
    for entries in page_edge_entries.values():
        counts.update(entries)

    min_occurrences = 2 if total_pages == 2 else max(3, (total_pages + 1) // 2)
    return {entry for entry, count in counts.items() if count >= min_occurrences}


def _group_by_page(
    raw_items: list[_RawBlock],
    repeated_edges: set[tuple[str, str]],
) -> list[list[_RawBlock]]:
    """Filter out headers/footers and group remaining blocks by page."""
    by_page: dict[int, list[_RawBlock]] = {}
    for item in raw_items:
        _, y0, _, y1 = item.bbox
        if _is_header_or_footer(
            y0, y1, item.page_height, item.text, item.kind, repeated_edges, item.page_y0
        ):
            continue
        by_page.setdefault(item.page_num, []).append(item)

    return [by_page[p] for p in sorted(by_page)]


def _order_page_blocks(items: list[_RawBlock]) -> list[_RawBlock]:
    """Order blocks on a page, preserving horizontal bands around full-width elements."""
    if not items:
        return []

    page_width = items[0].page_width
    top_to_bottom = sorted(items, key=lambda b: (b.bbox[1], b.bbox[0]))
    if not _is_two_column_page(items, page_width) or page_width <= 0:
        return top_to_bottom

    mid_x = page_width / 2.0
    ordered: list[_RawBlock] = []
    left_band: list[_RawBlock] = []
    right_band: list[_RawBlock] = []

    def _flush_band() -> None:
        if left_band:
            ordered.extend(sorted(left_band, key=lambda b: (b.bbox[1], b.bbox[0])))
            left_band.clear()
        if right_band:
            ordered.extend(sorted(right_band, key=lambda b: (b.bbox[1], b.bbox[0])))
            right_band.clear()

    for item in top_to_bottom:
        spans_center = item.bbox[0] < mid_x - 20.0 and item.bbox[2] > mid_x + 20.0
        if spans_center:
            _flush_band()
            item.column = -1
            ordered.append(item)
        elif ((item.bbox[0] + item.bbox[2]) / 2.0) >= mid_x:
            item.column = 1
            right_band.append(item)
        else:
            item.column = 0
            left_band.append(item)

    _flush_band()
    return ordered


def _is_two_column_page(items: list[_RawBlock], page_width: float) -> bool:
    """Detect whether a page uses a two-column text layout."""
    if page_width <= 0:
        return False

    text_items = [b for b in items if b.kind == "text"]
    if len(text_items) < 4:
        return False

    mid_x = page_width / 2.0
    left_items = [b for b in text_items if b.bbox[2] <= mid_x + 8.0]
    right_items = [b for b in text_items if b.bbox[0] >= mid_x - 8.0]
    if len(left_items) < 2 or len(right_items) < 2:
        return False

    has_side_by_side = any(
        min(lb.bbox[3], rb.bbox[3]) > max(lb.bbox[1], rb.bbox[1])
        for lb in left_items
        for rb in right_items
    )
    spanning_count = sum(
        1 for b in text_items if b.bbox[0] < mid_x - 15.0 and b.bbox[2] > mid_x + 15.0
    )

    return has_side_by_side and (spanning_count / len(text_items)) <= 0.55


def _estimate_body_font_size(raw_items: list[_RawBlock]) -> float:
    """Estimate typical body font size across the document."""
    sizes = [
        item.font_size
        for item in raw_items
        if item.kind == "text" and item.font_size > 0 and len(item.text) > 40
    ]
    if not sizes:
        sizes = [
            item.font_size
            for item in raw_items
            if item.kind == "text" and item.font_size > 0
        ]
    return float(median(sizes)) if sizes else 12.0


def _is_title_block(item: _RawBlock, body_font_size: float) -> bool:
    """Heuristic check for whether a text block is a section heading/title."""
    if item.kind != "text":
        return False

    text = item.text.strip()
    if not text or len(text) > 120 or len(text.split()) > 15 or text.count("\n") > 2:
        return False

    if text[-1] in {".", ",", ";", "،", "؛"}:
        return False

    is_larger = item.font_size >= body_font_size + 1.5
    is_short_bold = item.is_bold and item.font_size >= body_font_size - 0.5 and ":" not in text
    return is_larger or is_short_bold


def _merge_titles_with_paragraphs(
    ordered_items: list[_RawBlock],
    body_font_size: float,
) -> list[_RawBlock]:
    """Merge each title block with the body paragraph immediately below it."""
    merged: list[_RawBlock] = []
    i = 0

    while i < len(ordered_items):
        current = ordered_items[i]
        if i + 1 < len(ordered_items) and _is_title_block(current, body_font_size):
            nxt = ordered_items[i + 1]
            same_col = current.column == nxt.column
            vertical_gap = nxt.bbox[1] - current.bbox[3]
            is_body_next = nxt.kind == "text" and not _is_title_block(nxt, body_font_size)

            if same_col and is_body_next and -4.0 <= vertical_gap <= _MAX_TITLE_MERGE_GAP_PT:
                merged.append(
                    _RawBlock(
                        page_num=current.page_num,
                        page_height=current.page_height,
                        page_width=current.page_width,
                        bbox=_union_bbox(current.bbox, nxt.bbox),
                        text=f"{current.text}\n{nxt.text}",
                        kind="text",
                        font_size=nxt.font_size,
                        is_bold=False,
                        column=current.column,
                    )
                )
                i += 2
                continue

        merged.append(current)
        i += 1

    return merged


def _is_header_or_footer(
    y0: float,
    y1: float,
    page_height: float,
    text: str,
    kind: str,
    repeated_edges: set[tuple[str, str]],
    page_y0: float = 0.0,
) -> bool:
    """Return True if a text block is a repeated edge header/footer or page number."""
    if kind != "text" or page_height <= 0:
        return False

    zone = _edge_zone_name(y0, y1, page_height, _EDGE_ZONE_RATIO, page_y0)
    if zone is None:
        return False

    if (zone, _normalize_edge_text(text)) in repeated_edges:
        return True

    if _edge_zone_name(y0, y1, page_height, _OUTER_MARGIN_RATIO, page_y0) is not None:
        return bool(_PAGE_NUM_RE.match(" ".join(text.split())))

    return False


def _edge_zone_name(
    y0: float, y1: float, page_height: float, ratio: float, page_y0: float = 0.0
) -> str | None:
    """Return 'top', 'bottom', or None depending on whether a block is inside the edge band."""
    rel_y0 = y0 - page_y0
    rel_y1 = y1 - page_y0
    if rel_y1 <= page_height * ratio:
        return "top"
    if rel_y0 >= page_height * (1.0 - ratio):
        return "bottom"
    return None


def _normalize_edge_text(text: str) -> str:
    """Normalize digits and whitespace so numbered headers/footers match across pages."""
    collapsed = " ".join(text.split())
    return re.sub(r"\d+", "#", collapsed)


def _error_rate_style(error_rate: float) -> tuple[tuple[float, float, float], float]:
    """Map an error rate in [0.0, 1.0] to an RGB color tuple and fill opacity."""
    if error_rate >= 0.6:
        return (0.88, 0.18, 0.18), 0.42
    if error_rate >= 0.3:
        return (0.95, 0.62, 0.12), 0.34
    return (0.18, 0.72, 0.35), 0.25


def _validate_pdf_path(pdf_path: str | Path) -> Path:
    """Validate that the given path points to an existing PDF file."""
    if not isinstance(pdf_path, (str, Path)):
        raise TypeError(
            f"pdf_path must be a str or Path, got {type(pdf_path).__name__}."
        )

    if isinstance(pdf_path, str) and not pdf_path.strip():
        raise ValueError("pdf_path cannot be an empty string.")

    path = Path(pdf_path)

    if not path.exists():
        raise FileNotFoundError(f"PDF file not found: '{path}'")

    if path.is_dir():
        raise IsADirectoryError(f"Expected a PDF file, but got a directory: '{path}'")

    if path.suffix.lower() != ".pdf":
        raise ValueError(
            f"Expected a .pdf file, got '{path.suffix or 'no extension'}'."
        )

    return path


def _validate_bbox(bbox: Sequence[float]) -> tuple[float, float, float, float]:
    """Validate a bounding box sequence [x0, y0, x1, y1]."""
    if isinstance(bbox, (str, bytes)) or not isinstance(bbox, Sequence):
        raise TypeError("bbox must be a sequence of 4 numbers [x0, y0, x1, y1].")
    if len(bbox) != 4:
        raise ValueError(f"bbox must have exactly 4 coordinates, got {len(bbox)}.")

    coords: list[float] = []
    for val in bbox:
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            raise TypeError(
                f"bbox coordinates must be numeric, got {type(val).__name__}."
            )
        coords.append(float(val))

    x0, y0, x1, y1 = coords
    if x1 <= x0 or y1 <= y0:
        raise ValueError(
            f"Invalid bbox {coords}: expected x1 > x0 and y1 > y0."
        )
    return x0, y0, x1, y1


def _validate_output_path(output_path: str | Path) -> Path:
    """Validate destination image path and ensure its parent directory exists."""
    if not isinstance(output_path, (str, Path)):
        raise TypeError(
            f"output_path must be a str or Path, got {type(output_path).__name__}."
        )
    if isinstance(output_path, str) and not output_path.strip():
        raise ValueError("output_path cannot be an empty string.")

    out_path = Path(output_path)
    if out_path.exists() and out_path.is_dir():
        raise IsADirectoryError(
            f"output_path points to a directory instead of a file: '{out_path}'"
        )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    return out_path


def _validate_positive_dpi(dpi: int) -> None:
    """Validate that DPI is a positive integer."""
    if isinstance(dpi, bool) or not isinstance(dpi, int) or dpi <= 0:
        raise ValueError(f"dpi must be a positive integer, got {dpi!r}.")


def _validate_non_negative_padding(padding: float) -> float:
    """Validate that padding is a finite non-negative number."""
    if isinstance(padding, bool) or not isinstance(padding, (int, float)):
        raise TypeError(
            f"padding must be numeric, got {type(padding).__name__}."
        )
    pad_f = float(padding)
    if pad_f < 0:
        raise ValueError(f"padding must be non-negative, got {padding!r}.")
    return pad_f


def _validate_regions(
    regions: Sequence[dict[str, Any]],
) -> list[tuple[tuple[float, float, float, float], float]]:
    """Validate heatmap regions list of {'bbox': [...], 'error_rate': float}."""
    if isinstance(regions, (str, bytes)) or not isinstance(regions, Sequence):
        raise TypeError("regions must be a sequence of region dictionaries.")

    validated: list[tuple[tuple[float, float, float, float], float]] = []
    for idx, region in enumerate(regions):
        if not isinstance(region, dict):
            raise TypeError(
                f"Each region must be a dict, got {type(region).__name__} at index {idx}."
            )
        if "bbox" not in region or "error_rate" not in region:
            raise ValueError(
                f"Region at index {idx} must contain 'bbox' and 'error_rate' keys."
            )

        bbox = _validate_bbox(region["bbox"])
        rate = region["error_rate"]
        if isinstance(rate, bool) or not isinstance(rate, (int, float)):
            raise TypeError(
                f"error_rate at index {idx} must be numeric, got {type(rate).__name__}."
            )
        rate_f = float(rate)
        if rate_f < 0.0 or rate_f > 1.0:
            raise ValueError(
                f"error_rate at index {idx} must be between 0.0 and 1.0, got {rate_f}."
            )

        validated.append((bbox, rate_f))

    return validated


def find_uploaded_pdfs(uploads_dir: str | Path = UPLOADS_DIR) -> list[Path]:
    """Return sorted PDF file paths found inside the uploads directory."""
    directory = Path(uploads_dir)
    directory.mkdir(parents=True, exist_ok=True)
    return sorted(
        (
            entry
            for entry in directory.iterdir()
            if entry.is_file() and entry.suffix.lower() == ".pdf"
        ),
        key=lambda p: p.name.lower(),
    )


def select_pdf_from_uploads(uploads_dir: str | Path = UPLOADS_DIR) -> Path | None:
    """Discover PDFs in ``uploads_dir`` and select one (auto if single, prompt if multiple)."""
    directory = Path(uploads_dir)
    pdfs = find_uploaded_pdfs(directory)

    if not pdfs:
        print(
            f"No PDF files found in '{directory}'. "
            f"Please place at least one .pdf file inside '{directory}' and run again."
        )
        return None

    if len(pdfs) == 1:
        print(f"Found 1 PDF file: {pdfs[0].name} (processing automatically)")
        return pdfs[0]

    print(f"Found {len(pdfs)} PDF files in '{directory}':")
    for idx, pdf_file in enumerate(pdfs, start=1):
        print(f"  {idx}. {pdf_file.name}")

    while True:
        try:
            choice_raw = input(f"Enter file number to process (1-{len(pdfs)}): ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nSelection cancelled.")
            return None

        if choice_raw.isdigit():
            choice = int(choice_raw)
            if 1 <= choice <= len(pdfs):
                return pdfs[choice - 1]

        print(f"Invalid selection. Please enter a number between 1 and {len(pdfs)}.")


def _sanitize_file_stem(pdf_path: Path) -> str:
    """Build a filesystem-safe prefix from the original PDF filename."""
    cleaned = re.sub(r'[<>:"/\\|?*\s]+', "_", pdf_path.stem)
    cleaned = re.sub(r"_+", "_", cleaned).strip("_.")
    return cleaned or "document"


def _unique_output_path(
    directory: Path, stem: str, suffix_label: str, ext: str = ".png"
) -> Path:
    """Return a unique file path in ``directory`` without overwriting existing files."""
    directory.mkdir(parents=True, exist_ok=True)
    candidate = directory / f"{stem}_{suffix_label}{ext}"
    counter = 1
    while candidate.exists():
        candidate = directory / f"{stem}_{suffix_label}_{counter}{ext}"
        counter += 1
    return candidate


def process_uploaded_pdf(
    pdf_path: str | Path,
    crops_dir: str | Path = CROPS_DIR,
    outputs_dir: str | Path = OUTPUTS_DIR,
) -> dict[str, Any]:
    """Run extraction, crop all detected images, drawings, and tables, and render heatmap."""
    source = Path(pdf_path)
    stem = _sanitize_file_stem(source)
    total_pages, raw_blocks = _extract_raw_blocks(source)
    extracted_blocks = _serialize_blocks(raw_blocks)

    images_per_page: dict[int, int] = {p: 0 for p in range(1, total_pages + 1)}
    drawings_per_page: dict[int, int] = {p: 0 for p in range(1, total_pages + 1)}
    tables_per_page: dict[int, int] = {p: 0 for p in range(1, total_pages + 1)}
    blocks_to_crop: list[tuple[dict[str, Any], str]] = []

    kind_to_tag = {
        "image": "img",
        "drawing": "draw",
        "table": "table",
    }
    for raw_item, blk in zip(raw_blocks, extracted_blocks):
        pno = raw_item.page_num
        if raw_item.kind == "image":
            images_per_page[pno] += 1
        elif raw_item.kind == "drawing":
            drawings_per_page[pno] += 1
        elif raw_item.kind == "table":
            tables_per_page[pno] += 1

        if raw_item.kind in kind_to_tag:
            blocks_to_crop.append((blk, kind_to_tag[raw_item.kind]))

    warnings = _diagnose_unplaceable_images(source, raw_blocks)

    if not blocks_to_crop and extracted_blocks:
        blocks_to_crop.append((extracted_blocks[0], "block"))

    crop_paths: list[str] = []
    for blk, kind_tag in blocks_to_crop:
        crop_dest = _unique_output_path(
            Path(crops_dir),
            stem,
            f"p{blk['page_num']}_{kind_tag}_{blk['block_index']}",
        )
        try:
            crop_paths.append(
                crop_block_to_image(
                    source,
                    blk["page_num"],
                    blk["bbox"],
                    crop_dest,
                )
            )
        except (
            FileNotFoundError,
            IsADirectoryError,
            PermissionError,
            ValueError,
            TypeError,
            PDFExtractionError,
            OSError,
        ) as exc:
            msg = (
                f"Failed to crop {kind_tag} block {blk['block_index']} "
                f"on page {blk['page_num']}: {exc}"
            )
            logger.warning(msg)
            warnings.append(msg)

    heatmap_file: str | None = None
    if extracted_blocks:
        target_page = extracted_blocks[0]["page_num"]
        page_regions = [
            {"bbox": b["bbox"], "error_rate": 0.75 if i % 2 == 0 else 0.25}
            for i, b in enumerate(extracted_blocks)
            if b["page_num"] == target_page
        ][:3]
        if page_regions:
            heatmap_dest = _unique_output_path(
                Path(outputs_dir),
                stem,
                f"heatmap_p{target_page}",
            )
            heatmap_file = render_heatmap(
                source,
                target_page,
                page_regions,
                heatmap_dest,
            )

    return {
        "pdf_path": str(source),
        "total_pages": total_pages,
        "total_blocks": len(extracted_blocks),
        "blocks": extracted_blocks,
        "images_per_page": images_per_page,
        "total_images": sum(images_per_page.values()),
        "drawings_per_page": drawings_per_page,
        "total_drawings": sum(drawings_per_page.values()),
        "tables_per_page": tables_per_page,
        "total_tables": sum(tables_per_page.values()),
        "warnings": warnings,
        "crop_paths": crop_paths,
        "crop_path": crop_paths[0] if crop_paths else None,
        "heatmap_path": heatmap_file,
    }


def _diagnose_unplaceable_images(
    pdf_path: Path, raw_blocks: list[_RawBlock]
) -> list[str]:
    """Detect pages whose /Resources list images but content streams fail to decode."""
    warnings: list[str] = []
    extracted_img_pages = {
        item.page_num for item in raw_blocks if item.kind == "image"
    }
    try:
        with pymupdf.open(pdf_path) as doc:
            for idx, page in enumerate(doc):
                page_num = idx + 1
                res_images = page.get_images(full=True)
                if res_images and page_num not in extracted_img_pages:
                    if len(page.read_contents()) == 0:
                        msg = (
                            f"Page {page_num}: /Resources lists {len(res_images)} image(s), "
                            "but the page content stream is empty or corrupted (cannot be decoded/placed)."
                        )
                        logger.warning(msg)
                        warnings.append(msg)
    except (pymupdf.FileDataError, RuntimeError, OSError, ValueError) as exc:
        msg = f"Could not inspect unplaceable image resources in '{pdf_path}': {exc}"
        logger.warning(msg)
        warnings.append(msg)
    return warnings


def main() -> None:
    """Discover uploaded PDFs, select one, and process it cleanly."""
    CROPS_DIR.mkdir(parents=True, exist_ok=True)
    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)

    selected_pdf = select_pdf_from_uploads(UPLOADS_DIR)
    if selected_pdf is None:
        return

    try:
        result = process_uploaded_pdf(selected_pdf, CROPS_DIR, OUTPUTS_DIR)
        print(f"\nProcessed: {selected_pdf.name}")
        print(f"Total pages: {result['total_pages']}")
        print(f"Total extracted blocks: {result['total_blocks']}")
        print(f"Total embedded images extracted: {result['total_images']}")
        print(f"Total vector drawings extracted: {result['total_drawings']}")
        print(f"Total tables extracted: {result['total_tables']}")

        print("\nVisual elements & tables per page:")
        for pno in range(1, result["total_pages"] + 1):
            img_c = result["images_per_page"][pno]
            drw_c = result["drawings_per_page"][pno]
            tbl_c = result["tables_per_page"][pno]
            print(f"  Page {pno}: images={img_c}, drawings={drw_c}, tables={tbl_c}")

        if result["warnings"]:
            print("\nWarnings:")
            for warn in result["warnings"]:
                print(f"  - {warn}")

        if result["blocks"]:
            print("\nFirst 5 blocks:")
            for blk in result["blocks"][:5]:
                preview = blk["text"].replace("\n", " | ")[:80]
                print(
                    f"  [{blk['block_index']}] page={blk['page_num']} "
                    f"bbox={blk['bbox']} text={preview!r}"
                )

        if result["crop_paths"]:
            print(f"\nSaved {len(result['crop_paths'])} crop(s):")
            for cp in result["crop_paths"][:10]:
                print(f"  - {cp}")
            if len(result["crop_paths"]) > 10:
                print(f"  ... and {len(result['crop_paths']) - 10} more")

        if result["heatmap_path"]:
            print(f"Saved sample heatmap: {result['heatmap_path']}")
    except (
        FileNotFoundError,
        IsADirectoryError,
        PermissionError,
        ValueError,
        TypeError,
        PDFExtractionError,
    ) as err:
        print(f"Error: {err}")


if __name__ == "__main__":
    main()
