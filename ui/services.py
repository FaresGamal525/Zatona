"""Backend integration services (PDF, AI, and PostgreSQL) for the Zatona UI."""

from __future__ import annotations

from pathlib import Path
import re
import unicodedata
import streamlit as st

import db_manager
from ai_engine import (
    classify_blocks_into_concepts,
    confidence_priority,
    generate_margin_note,
    sort_by_confidence_priority,
)
from pdf_slicer import (
    CROPS_DIR,
    UPLOADS_DIR,
    crop_block_to_image,
    extract_blocks,
)
from ui.state import all_quiz_results, get_concept_context

IGNORED_VISUAL_LABELS = {"[image]", "[drawing]", "[table]", "[picture]"}

_ARABIC_GLYPH_FIXES = (
    ("األ", "الأ"),
    ("اإل", "الإ"),
    ("اآل", "الآ"),
    ("اال", "الا"),
    ("عىل", "على"),
    ("إىل", "إلى"),
    ("حىت", "حتى"),
    ("اليت", "التي"),
    ("الذى", "الذي"),
    ("األوىل", "الأولى"),
    ("الأوىل", "الأولى"),
    ("األولى", "الأولى"),
    ("أوىل", "أولى"),
    ("مىت", "متى"),
    ("لدى", "لدى"),
)


def normalize_arabic_pdf_text(text: str) -> str:
    """Normalize Arabic Presentation Forms and common PyMuPDF ligature/glyph swaps."""
    if not text:
        return ""
    cleaned = unicodedata.normalize("NFKC", text)
    # Remove zero-width / directional control chars that scramble rendering
    cleaned = re.sub(r"[\u200b-\u200f\u202a-\u202e\ufeff]", "", cleaned)
    for bad, good in _ARABIC_GLYPH_FIXES:
        cleaned = cleaned.replace(bad, good)
    # Fix word-initial/medial reversed 'ل'+'ا' in common Arabic words like 'األ...' -> 'الأ...'
    cleaned = re.sub(r"\bال([أإآ])", r"ال\1", cleaned)
    return cleaned


def is_db_connected() -> bool:
    """Return True if PostgreSQL is reachable via db_manager."""
    try:
        with db_manager.get_connection():
            return True
    except Exception:
        return False


def save_uploaded_pdf(uploaded_file) -> Path:
    """Persist an uploaded PDF in storage/uploads for slicing and heatmaps."""
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    safe_name = Path(uploaded_file.name).name
    dest_path = UPLOADS_DIR / safe_name
    dest_path.write_bytes(uploaded_file.getvalue())
    return dest_path


def analyze_lecture(uploaded_file, use_mock: bool = True) -> bool:
    """Save the uploaded PDF, extract blocks, classify concepts, and persist to DB."""
    saved_path = save_uploaded_pdf(uploaded_file)
    total_pages, blocks = extract_blocks(saved_path)

    if not blocks:
        raise ValueError("No content could be extracted from this PDF.")

    text_blocks = [
        block
        for block in blocks
        if str(block.get("text", "")).strip()
        and str(block.get("text", "")).strip().lower() not in IGNORED_VISUAL_LABELS
    ]

    if not text_blocks:
        raise ValueError(
            "No readable text was found. The PDF may contain scanned images only."
        )

    concepts = classify_blocks_into_concepts(text_blocks, use_mock=use_mock)
    blocks_map = {int(block["block_index"]): block for block in text_blocks}

    for index, concept in enumerate(concepts, start=1):
        concept["concept_id"] = index
        related_blocks = [
            blocks_map[int(block_index)]
            for block_index in concept.get("block_indices", [])
            if int(block_index) in blocks_map
        ]
        concept["context_text"] = normalize_arabic_pdf_text(
            "\n".join(block.get("text", "") for block in related_blocks)
        )
        concept["pages"] = sorted(
            {block.get("page_num", 1) for block in related_blocks}
        )
        concept["related_blocks"] = related_blocks

    doc_id = None
    if is_db_connected():
        try:
            existing_docs = db_manager.get_documents()
            duplicate = next(
                (
                    d
                    for d in existing_docs
                    if d.get("title") == uploaded_file.name
                    and d.get("student_id") == st.session_state.student_id
                ),
                None,
            )
            if duplicate:
                dup_id = int(duplicate["doc_id"])
                with db_manager.get_connection() as conn:
                    with conn.cursor() as cur:
                        cur.execute(
                            """
                            SELECT COUNT(*)
                            FROM quiz_answers qa
                            JOIN quizzes qz ON qz.quiz_id = qa.quiz_id
                            WHERE qz.doc_id = %s
                            """,
                            (dup_id,),
                        )
                        if int(cur.fetchone()[0]) == 0:
                            cur.execute("DELETE FROM documents WHERE doc_id = %s", (dup_id,))

            doc_id = db_manager.save_document_structure(
                title=uploaded_file.name,
                file_path=str(saved_path),
                total_pages=total_pages,
                concepts_with_blocks=[
                    {
                        "concept_name": c.get("concept_name", f"Concept {i}"),
                        "is_approved": True,
                        "blocks": c.get("related_blocks") or [],
                    }
                    for i, c in enumerate(concepts, start=1)
                ],
                student_id=st.session_state.student_id,
            )
            saved_concepts = db_manager.get_concepts(doc_id)
            for local_c, db_c in zip(concepts, saved_concepts):
                local_c["concept_id"] = int(db_c["concept_id"])
        except Exception:
            doc_id = None

    st.session_state.doc_id = doc_id
    st.session_state.quiz_id = None
    st.session_state.lecture_name = uploaded_file.name
    st.session_state.pdf_path = str(saved_path)
    st.session_state.total_pages = total_pages
    st.session_state.blocks = blocks
    st.session_state.concepts = concepts
    st.session_state.concept_crops = {}
    st.session_state.questions = []
    st.session_state.quiz_generated = False
    st.session_state.quiz_page = 0
    st.session_state.quiz_answers = {}
    st.session_state.quiz_results = {}
    st.session_state.db_quiz_results = {}
    st.session_state.compiled_pdf_path = None
    st.session_state.heatmap_paths = {}
    st.session_state.analysis_done = True
    return True


def load_document_from_db(doc: dict) -> None:
    """Load a previously saved document, its concepts/blocks, and past quiz answers from PostgreSQL."""
    doc_id = int(doc["doc_id"])
    db_concepts = db_manager.get_concepts(doc_id)

    all_blocks: list[dict] = []
    formatted_concepts: list[dict] = []
    for c in db_concepts:
        c_blocks = c.get("blocks") or []
        all_blocks.extend(c_blocks)
        ctx = normalize_arabic_pdf_text(
            "\n".join(b.get("text", "") for b in c_blocks)
        )
        clean_ctx = " ".join(ctx.split())
        fallback_summary = (
            clean_ctx[:180] + "..." if len(clean_ctx) > 180 else clean_ctx
        )
        formatted_concepts.append(
            {
                "concept_id": int(c["concept_id"]),
                "concept_name": c["concept_name"],
                "summary": fallback_summary,
                "block_indices": [int(b["block_index"]) for b in c_blocks],
                "context_text": ctx,
                "pages": sorted({int(b.get("page_num", 1)) for b in c_blocks}),
                "related_blocks": c_blocks,
            }
        )

    pdf_file_path = doc.get("file_path")
    if pdf_file_path and Path(pdf_file_path).exists():
        try:
            _, extracted = extract_blocks(pdf_file_path)
            visual_blocks = [
                b
                for b in extracted
                if str(b.get("text", "")).strip().lower() in IGNORED_VISUAL_LABELS
            ]
            all_blocks.extend(visual_blocks)
        except Exception:
            pass

    st.session_state.doc_id = doc_id
    st.session_state.quiz_id = None
    st.session_state.lecture_name = (
        doc.get("title") or Path(doc.get("file_path", "Lecture")).name
    )
    st.session_state.pdf_path = doc.get("file_path")
    st.session_state.total_pages = int(doc.get("total_pages") or 0)
    st.session_state.blocks = all_blocks
    st.session_state.concepts = formatted_concepts
    st.session_state.concept_crops = {}
    st.session_state.questions = []
    st.session_state.quiz_generated = False
    st.session_state.quiz_page = 0
    st.session_state.quiz_answers = {}
    st.session_state.quiz_results = {}
    st.session_state.db_quiz_results = {}
    st.session_state.compiled_pdf_path = None
    st.session_state.heatmap_paths = {}
    st.session_state.analysis_done = True

    student_id = st.session_state.student_id
    if student_id:
        try:
            with db_manager.get_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        SELECT
                            q.concept_id,
                            q.question_text,
                            q.correct_answer,
                            qo.option_text,
                            qa.is_correct,
                            qa.confidence,
                            qa.margin_note
                        FROM quiz_answers qa
                        JOIN quizzes qz ON qz.quiz_id = qa.quiz_id
                        JOIN questions q ON q.question_id = qa.question_id
                        LEFT JOIN question_options qo ON qo.option_id = qa.selected_option_id
                        WHERE qz.student_id = %s AND qz.doc_id = %s
                        ORDER BY qa.answered_at DESC, qa.answer_id DESC
                        """,
                        (student_id, doc_id),
                    )
                    for idx, row in enumerate(cur.fetchall()):
                        cid, q_text, corr_ans, sel_ans, is_corr, conf, m_note = row
                        st.session_state.db_quiz_results[f"db_{idx}"] = {
                            "concept_id": int(cid),
                            "is_correct": bool(is_corr),
                            "confidence": conf,
                            "priority": confidence_priority(bool(is_corr), conf),
                            "question": q_text or "",
                            "wrong_ans": sel_ans or "",
                            "correct_ans": corr_ans or "",
                            "margin_note": m_note,
                        }
        except Exception:
            pass


def crop_concept_snippet(concept: dict) -> str | None:
    """Crop a representative visual or text block for a concept and cache its path."""
    concept_id = concept.get("concept_id")
    cached = st.session_state.concept_crops.get(concept_id)
    if cached and Path(cached).exists():
        return cached

    pdf_path = st.session_state.pdf_path
    related_blocks = concept.get("related_blocks") or []
    if not pdf_path or not Path(pdf_path).exists() or not related_blocks:
        return None

    first_block = related_blocks[0]
    concept_pages = {int(b.get("page_num", 1)) for b in related_blocks}
    target_block = first_block

    visual_candidates = [
        b
        for b in st.session_state.blocks
        if str(b.get("text", "")).strip().lower() in IGNORED_VISUAL_LABELS
        and int(b.get("page_num", 0)) in concept_pages
        and b.get("bbox")
    ]
    if visual_candidates:
        first_page = int(first_block.get("page_num", 1))

        def _distance_to_concept(vb: dict) -> tuple[int, float]:
            vb_page = int(vb.get("page_num", 0))
            vb_y = (float(vb["bbox"][1]) + float(vb["bbox"][3])) / 2.0
            same_page_blocks = [
                rb for rb in related_blocks if int(rb.get("page_num", 0)) == vb_page and rb.get("bbox")
            ]
            if same_page_blocks:
                min_dy = min(
                    abs(vb_y - (float(rb["bbox"][1]) + float(rb["bbox"][3])) / 2.0)
                    for rb in same_page_blocks
                )
            else:
                first_y = float((first_block.get("bbox") or [0, 0, 0, 0])[1])
                min_dy = abs(vb_y - first_y)
            return (0 if vb_page == first_page else 1, min_dy)

        target_block = min(visual_candidates, key=_distance_to_concept)

    page_num = int(target_block.get("page_num", 1))
    bbox = target_block.get("bbox")
    if not bbox:
        return None

    CROPS_DIR.mkdir(parents=True, exist_ok=True)
    stem = Path(pdf_path).stem.replace(" ", "_")
    out_path = CROPS_DIR / f"{stem}_concept_{concept_id}_p{page_num}.png"
    crop_str = crop_block_to_image(pdf_path, page_num, bbox, out_path)
    st.session_state.concept_crops[concept_id] = crop_str
    return crop_str


def compute_concept_error_rates() -> dict[int, float]:
    """Compute per-concept error rate (0.0 to 1.0) from recorded quiz answers."""
    stats: dict[int, list[bool]] = {}
    for result in all_quiz_results():
        cid = result.get("concept_id")
        if cid is not None:
            stats.setdefault(int(cid), []).append(bool(result.get("is_correct")))

    return {
        cid: (sum(1 for ok in outcomes if not ok) / len(outcomes) if outcomes else 0.0)
        for cid, outcomes in stats.items()
    }


def evaluate_quiz_question(
    index: int,
    question: dict,
    selected_answer: str,
    confidence: str,
    use_mock: bool,
) -> None:
    """Check one quiz question, generate margin note if needed, and persist to DB."""
    options = question["options"]
    selected_index = options.index(selected_answer)
    correct_index = question["correct_index"]
    is_correct = selected_index == correct_index
    cid = question.get("concept_id")

    margin_note = None
    if not is_correct or confidence == "guess":
        margin_note = generate_margin_note(
            question.get("question", ""),
            selected_answer,
            options[correct_index],
            get_concept_context(cid),
            use_mock=use_mock,
        )

    if (
        st.session_state.quiz_id
        and question.get("question_id")
        and question.get("option_ids")
    ):
        try:
            ans_res = db_manager.submit_answer(
                st.session_state.quiz_id,
                int(question["question_id"]),
                int(question["option_ids"][selected_index]),
                confidence,
            )
            if margin_note:
                db_manager.set_margin_note(int(ans_res["answer_id"]), margin_note)
        except Exception:
            pass

    st.session_state.quiz_results[index] = {
        "concept_id": cid,
        "is_correct": is_correct,
        "confidence": confidence,
        "priority": confidence_priority(is_correct, confidence),
        "question": question.get("question", ""),
        "wrong_ans": selected_answer,
        "correct_ans": options[correct_index],
        "margin_note": margin_note,
    }


def build_study_guide_data(
    title: str,
    subtitle: str,
    course_name: str,
    include_crops: bool = True,
    include_margin_notes: bool = True,
) -> dict:
    """Build the dictionary expected by pdf_compiler.compile_study_guide_pdf."""
    prioritized_results = sort_by_confidence_priority(all_quiz_results())
    top_result_by_concept: dict[int, dict] = {}
    for res in prioritized_results:
        cid = res.get("concept_id")
        if cid is not None and int(cid) not in top_result_by_concept:
            top_result_by_concept[int(cid)] = res

    db_notes_by_concept: dict[int, str] = {}
    if (
        is_db_connected()
        and st.session_state.student_id
        and st.session_state.doc_id
    ):
        try:
            rev_data = db_manager.get_revision_data(
                st.session_state.student_id,
                st.session_state.doc_id,
            )
            for sec in rev_data.get("sections", []):
                w_cid = sec.get("concept_id")
                for wa in sec.get("margin_notes", []):
                    if (
                        w_cid is not None
                        and wa.get("margin_note")
                        and int(w_cid) not in db_notes_by_concept
                    ):
                        db_notes_by_concept[int(w_cid)] = wa["margin_note"]
        except Exception:
            pass

    items_with_priority = []
    for concept in st.session_state.concepts:
        cid = concept.get("concept_id")
        pages = concept.get("pages") or []
        page_number = pages[0] if pages else None

        summary_text = normalize_arabic_pdf_text(concept.get("summary", ""))
        context_lines = [
            normalize_arabic_pdf_text(line.strip())
            for line in (concept.get("context_text") or "").splitlines()
            if len(line.strip()) >= 12
        ]
        # Avoid repeating the same fallback summary as fragmented bullets
        summary_norm = " ".join(summary_text.rstrip(".").split())
        bullets = [
            line
            for line in context_lines[:4]
            if line not in summary_norm
        ]

        image_uri = None
        if include_crops:
            crop_path = crop_concept_snippet(concept)
            if crop_path and Path(crop_path).exists():
                image_uri = Path(crop_path).resolve().as_uri()

        margin_note = None
        top_res = top_result_by_concept.get(int(cid)) if cid is not None else None
        if include_margin_notes:
            if top_res and (
                not top_res.get("is_correct") or top_res.get("confidence") == "guess"
            ):
                margin_note = top_res.get("margin_note") or generate_margin_note(
                    top_res.get("question", ""),
                    top_res.get("wrong_ans", ""),
                    top_res.get("correct_ans", ""),
                    concept.get("context_text", ""),
                )
            elif cid is not None and int(cid) in db_notes_by_concept:
                margin_note = db_notes_by_concept[int(cid)]

        prio = (
            confidence_priority(
                bool(top_res.get("is_correct")),
                top_res.get("confidence"),
            )
            if top_res
            else 4
        )
        items_with_priority.append(
            (
                prio,
                {
                    "heading": normalize_arabic_pdf_text(
                        concept.get("concept_name", f"مفهوم {cid}")
                    ),
                    "page_number": page_number,
                    "summary": summary_text,
                    "bullets": bullets,
                    "image_path": image_uri,
                    "margin_note": normalize_arabic_pdf_text(margin_note or "") or None,
                },
            )
        )

    items = [item for _, item in sorted(items_with_priority, key=lambda pair: pair[0])]
    return {
        "title": title,
        "subtitle": subtitle,
        "course_name": course_name,
        "sections": [
            {
                "title": "المفاهيم الأساسية والمراجعة",
                "items": items,
            }
        ],
    }
