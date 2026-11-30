"""PDF Engine module for Adaptive PDF Compiler.

This module implements the first stage of the PDF Engine: extracting blocks
with their 1-based page numbers, bounding box coordinates, and text content from
a PDF file using PyMuPDF, while filtering out page headers and footers.
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path
from typing import Any

import pymupdf

_OUTER_MARGIN_RATIO = 0.05
_EDGE_ZONE_RATIO = 0.10


class PDFExtractionError(Exception):
    """Raised when a PDF file cannot be opened or parsed for block extraction."""


def extract_blocks(pdf_path: str | Path) -> tuple[int, list[dict[str, Any]]]:
    """Extract content blocks from every page of a PDF document.

    Page numbers in the returned data are 1-based (page 1 is the first page).
    Headers and footers are filtered out automatically.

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
    path = _validate_pdf_path(pdf_path)

    try:
        with pymupdf.open(path) as doc:
            if doc.needs_pass:
                raise PermissionError(
                    f"PDF file '{path}' is password-protected and cannot be read without authentication."
                )

            total_pages = len(doc)
            if total_pages == 0:
                raise ValueError(f"PDF file '{path}' contains no pages.")

            raw_items = _collect_page_blocks(doc, path)
    except (PermissionError, ValueError, PDFExtractionError):
        raise
    except (pymupdf.FileDataError, RuntimeError, OSError) as exc:
        raise PDFExtractionError(
            f"Failed to open or read PDF file '{path}': {exc}"
        ) from exc

    repeated_edges = _find_repeated_edge_texts(raw_items, total_pages)

    blocks: list[dict[str, Any]] = []
    for page_num, page_height, bbox, text in raw_items:
        _, y0, _, y1 = bbox
        if _is_header_or_footer(y0, y1, page_height, text, repeated_edges):
            continue

        blocks.append(
            {
                "block_index": len(blocks),
                "page_num": page_num,
                "bbox": [
                    round(bbox[0], 2),
                    round(bbox[1], 2),
                    round(bbox[2], 2),
                    round(bbox[3], 2),
                ],
                "text": text,
            }
        )

    return total_pages, blocks


def _collect_page_blocks(
    doc: pymupdf.Document, path: Path
) -> list[tuple[int, float, tuple[float, float, float, float], str]]:
    """Read and validate raw blocks across all pages using 1-based page numbers."""
    items: list[tuple[int, float, tuple[float, float, float, float], str]] = []

    for page_idx, page in enumerate(doc):
        page_num = page_idx + 1  # External contract uses 1-based page numbers.
        page_height = float(page.rect.height)

        try:
            raw_blocks = page.get_text("blocks", sort=True)
        except Exception as exc:
            raise PDFExtractionError(
                f"Failed to extract blocks from page {page_num} of '{path}': {exc}"
            ) from exc

        for raw_block in raw_blocks:
            x0, y0, x1, y1, raw_content, _block_no, raw_type = raw_block

            if x1 <= x0 or y1 <= y0:
                continue

            text = str(raw_content).strip() if raw_content is not None else ""
            if raw_type == 0 and not text:
                continue

            items.append(
                (
                    page_num,
                    page_height,
                    (float(x0), float(y0), float(x1), float(y1)),
                    text,
                )
            )

    return items


def _find_repeated_edge_texts(
    raw_items: list[tuple[int, float, tuple[float, float, float, float], str]],
    total_pages: int,
) -> set[str]:
    """Identify normalized text appearing in top/bottom margins across most pages."""
    if total_pages < 3:
        return set()

    page_edge_texts: dict[int, set[str]] = {}
    for page_num, page_height, bbox, text in raw_items:
        if page_height <= 0:
            continue
        _, y0, _, y1 = bbox
        if _in_edge_zone(y0, y1, page_height, _EDGE_ZONE_RATIO):
            page_edge_texts.setdefault(page_num, set()).add(
                _normalize_edge_text(text)
            )

    counts: Counter[str] = Counter()
    for texts in page_edge_texts.values():
        counts.update(texts)

    min_occurrences = max(3, total_pages // 2)
    return {text for text, count in counts.items() if count >= min_occurrences}


def _is_header_or_footer(
    y0: float,
    y1: float,
    page_height: float,
    text: str,
    repeated_edges: set[str],
) -> bool:
    """Return True if a block lies in the outer page margin or is a repeated edge block."""
    if page_height <= 0:
        return False

    if _in_edge_zone(y0, y1, page_height, _OUTER_MARGIN_RATIO):
        return True

    if _in_edge_zone(y0, y1, page_height, _EDGE_ZONE_RATIO):
        return _normalize_edge_text(text) in repeated_edges

    return False


def _in_edge_zone(y0: float, y1: float, page_height: float, ratio: float) -> bool:
    """Return True if a block sits completely inside the top or bottom page band."""
    return y1 <= page_height * ratio or y0 >= page_height * (1.0 - ratio)


def _normalize_edge_text(text: str) -> str:
    """Normalize digits and whitespace so numbered headers/footers match across pages."""
    collapsed = " ".join(text.split())
    return re.sub(r"\d+", "#", collapsed)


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


if __name__ == "__main__":
    sample_pdf = Path("storage/uploads/test.pdf")

    try:
        total_pages, extracted_blocks = extract_blocks(sample_pdf)
        print(f"Total pages: {total_pages}")
        print(f"Total extracted blocks: {len(extracted_blocks)}")
        print("\nFirst 3 blocks:")
        for blk in extracted_blocks[:3]:
            print(blk)
    except (
        FileNotFoundError,
        PermissionError,
        ValueError,
        TypeError,
        PDFExtractionError,
    ) as err:
        print(f"Error: {err}")
