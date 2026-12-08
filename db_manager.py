"""Database manager for Adaptive PDF Compiler (Zatona) using PostgreSQL."""

from __future__ import annotations

import hashlib
import os
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from dotenv import load_dotenv
import psycopg2
from psycopg2.extras import Json, RealDictCursor

BASE_DIR = Path(__file__).resolve().parent
SCHEMA_PATH = BASE_DIR / "database.sql"

load_dotenv(BASE_DIR / ".env")

VALID_CONFIDENCE_LEVELS = {"sure", "unsure", "guess"}
BEFORE_QUIZ_TYPES = ("pre_revision", "before", "diagnostic")
AFTER_QUIZ_TYPES = ("post_revision", "after", "revision")


def _hash_password(password: str) -> str:
    """Create a deterministic salted SHA-256 hash for sample/local credentials."""
    return hashlib.sha256(password.encode("utf-8")).hexdigest()


def _get_db_connect_kwargs() -> dict[str, Any]:
    """Build psycopg2 connection parameters from environment variables."""
    database_url = os.getenv("DATABASE_URL")
    if database_url:
        return {"dsn": database_url}

    return {
        "host": os.getenv("DB_HOST", "localhost"),
        "port": int(os.getenv("DB_PORT", "5432")),
        "dbname": os.getenv("DB_NAME", "zatona_db"),
        "user": os.getenv("DB_USER", "postgres"),
        "password": os.getenv("DB_PASSWORD", "postgres"),
    }


@contextmanager
def get_connection() -> Iterator[Any]:
    """Yield a PostgreSQL connection that commits on success and rolls back on error."""
    conn = psycopg2.connect(**_get_db_connect_kwargs())
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _compute_mastery_status(attempts: int, mastery_score: float, threshold: float) -> str:
    """Apply mastery classification rules for a given attempt count and score."""
    if attempts == 0:
        return "Untested"
    if attempts < 3:
        return "Insufficient"
    if mastery_score < threshold:
        return "Weak"
    return "Good"


def _normalize_bbox(bbox: Any) -> list[float]:
    """Validate and normalize a 4-element bounding box [x0, y0, x1, y1]."""
    if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
        raise ValueError(f"bbox must be a 4-element sequence [x0, y0, x1, y1], got: {bbox!r}")
    return [float(coord) for coord in bbox]


def _normalize_confidence(confidence: str | None) -> str | None:
    """Validate optional confidence label ('sure', 'unsure', 'guess')."""
    if confidence is None:
        return None
    if not isinstance(confidence, str):
        raise ValueError(
            f"Invalid confidence {confidence!r}. Must be one of {sorted(VALID_CONFIDENCE_LEVELS)}."
        )
    cleaned = confidence.strip().lower()
    if not cleaned:
        return None
    if cleaned not in VALID_CONFIDENCE_LEVELS:
        raise ValueError(
            f"Invalid confidence {confidence!r}. Must be one of {sorted(VALID_CONFIDENCE_LEVELS)}."
        )
    return cleaned


def init_db() -> None:
    """Execute database.sql to create tables/views/indexes and seed two sample students."""
    if not SCHEMA_PATH.exists():
        raise FileNotFoundError(f"Schema file not found: {SCHEMA_PATH}")

    schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")
    sample_students = [
        ("Ahmed Ali", "ahmed@zatona.edu", _hash_password("student123")),
        ("Sara Mohamed", "sara@zatona.edu", _hash_password("student123")),
    ]

    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(schema_sql)
            cur.executemany(
                """
                INSERT INTO students (name, email, password_hash)
                VALUES (%s, %s, %s)
                ON CONFLICT (email) DO NOTHING
                """,
                sample_students,
            )


def save_document_structure(
    title: str,
    file_path: str,
    total_pages: int,
    concepts_with_blocks: list[dict[str, Any]],
    student_id: int | None = None,
) -> int:
    """Save a PDF document, its extracted concepts, and their content blocks. Returns doc_id."""
    if not title or not title.strip():
        raise ValueError("title must be a non-empty string.")
    if not file_path or not str(file_path).strip():
        raise ValueError("file_path must be a non-empty string.")
    if int(total_pages) <= 0:
        raise ValueError("total_pages must be greater than 0.")

    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO documents (student_id, title, file_path, total_pages)
                VALUES (%s, %s, %s, %s)
                RETURNING doc_id
                """,
                (student_id, title.strip(), str(file_path).strip(), int(total_pages)),
            )
            doc_id = cur.fetchone()[0]

            for concept in concepts_with_blocks:
                concept_name = (
                    concept.get("concept_name")
                    or concept.get("name")
                    or concept.get("concept")
                    or ""
                ).strip()
                if not concept_name:
                    raise ValueError("Each concept must include a non-empty 'concept_name'.")

                is_approved = bool(concept.get("is_approved", False))
                cur.execute(
                    """
                    INSERT INTO concepts (doc_id, concept_name, is_approved)
                    VALUES (%s, %s, %s)
                    RETURNING concept_id
                    """,
                    (doc_id, concept_name, is_approved),
                )
                concept_id = cur.fetchone()[0]

                blocks = concept.get("blocks") or []
                for idx, block in enumerate(blocks):
                    block_index = block.get("block_index", idx)
                    if int(block_index) < 0:
                        raise ValueError(f"Invalid block_index: {block_index!r}")

                    page_num = (
                        block.get("page_num")
                        or block.get("page_number")
                        or block.get("page")
                    )
                    if page_num is None or int(page_num) < 1:
                        raise ValueError(f"Invalid block page_num: {page_num!r}")

                    text = block.get("text")
                    if text is None:
                        text = block.get("raw_text", "")
                    bbox = _normalize_bbox(block.get("bbox", [0.0, 0.0, 0.0, 0.0]))

                    cur.execute(
                        """
                        INSERT INTO content_blocks (concept_id, block_index, page_num, text, bbox)
                        VALUES (%s, %s, %s, %s, %s)
                        """,
                        (concept_id, int(block_index), int(page_num), str(text), Json(bbox)),
                    )

    return int(doc_id)


def get_students() -> list[dict[str, Any]]:
    """Return all registered students (excluding password hashes)."""
    with get_connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT student_id, name, email, created_at
                FROM students
                ORDER BY student_id ASC
                """
            )
            return [dict(row) for row in cur.fetchall()]


def get_documents() -> list[dict[str, Any]]:
    """Return all uploaded documents ordered from newest to oldest."""
    with get_connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT doc_id, student_id, title, file_path, total_pages, uploaded_at
                FROM documents
                ORDER BY uploaded_at DESC, doc_id DESC
                """
            )
            return [dict(row) for row in cur.fetchall()]


def get_concepts(doc_id: int, approved_only: bool = False) -> list[dict[str, Any]]:
    """Return concepts for a document along with their associated content block texts."""
    with get_connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            query = """
                SELECT concept_id, doc_id, concept_name, is_approved, created_at
                FROM concepts
                WHERE doc_id = %s
            """
            params: list[Any] = [doc_id]
            if approved_only:
                query += " AND is_approved = TRUE"
            query += " ORDER BY concept_id ASC"

            cur.execute(query, params)
            concepts = [dict(row) for row in cur.fetchall()]
            if not concepts:
                return []

            concept_ids = [c["concept_id"] for c in concepts]
            cur.execute(
                """
                SELECT block_id, concept_id, block_index, page_num, text, bbox
                FROM content_blocks
                WHERE concept_id = ANY(%s)
                ORDER BY page_num ASC, block_index ASC, block_id ASC
                """,
                (concept_ids,),
            )
            blocks_by_concept: dict[int, list[dict[str, Any]]] = {cid: [] for cid in concept_ids}
            for row in cur.fetchall():
                block = dict(row)
                cid = block.pop("concept_id")
                blocks_by_concept[cid].append(block)

            for concept in concepts:
                blocks = blocks_by_concept[concept["concept_id"]]
                joined_text = "\n".join(b["text"] for b in blocks if b.get("text"))
                concept["blocks"] = blocks
                concept["texts"] = [b["text"] for b in blocks]
                concept["text"] = joined_text
                concept["context_text"] = joined_text

            return concepts


def _parse_question_options(q: dict[str, Any]) -> tuple[list[tuple[str, bool]], str | None]:
    """Normalize options from either list[str]+correct_index or list[dict]."""
    raw_options = q.get("options") or []
    if not raw_options:
        raise ValueError("Each question must include a non-empty 'options' list.")

    parsed: list[tuple[str, bool]] = []
    correct_answer_text: str | None = q.get("correct_answer")

    if isinstance(raw_options[0], dict):
        for opt in raw_options:
            opt_text = str(opt.get("option_text") or opt.get("text") or "").strip()
            if not opt_text:
                raise ValueError("Option text cannot be empty.")
            is_correct = bool(opt.get("is_correct", False))
            parsed.append((opt_text, is_correct))
            if is_correct:
                correct_answer_text = opt_text
    else:
        correct_index = q.get("correct_index")
        if correct_index is None or not (0 <= int(correct_index) < len(raw_options)):
            raise ValueError(f"Invalid correct_index {correct_index!r} for options.")
        correct_idx = int(correct_index)
        for idx, opt in enumerate(raw_options):
            opt_text = str(opt).strip()
            if not opt_text:
                raise ValueError("Option text cannot be empty.")
            is_correct = idx == correct_idx
            parsed.append((opt_text, is_correct))
            if is_correct:
                correct_answer_text = opt_text

    if not any(is_corr for _, is_corr in parsed):
        raise ValueError("Each question must have exactly one correct option.")

    return parsed, correct_answer_text


def save_questions(questions: list[dict]) -> None:
    """Persist generated questions and their options into PostgreSQL."""
    if not questions:
        return

    with get_connection() as conn:
        with conn.cursor() as cur:
            for q in questions:
                concept_id = q.get("concept_id")
                if concept_id is None:
                    raise ValueError("Each question must specify 'concept_id'.")

                question_text = (q.get("question_text") or q.get("question") or "").strip()
                if not question_text:
                    raise ValueError("Each question must have non-empty 'question_text' or 'question'.")

                question_type = str(q.get("question_type", "mcq")).strip().lower()
                is_approved = bool(q.get("is_approved", False))
                options, correct_answer = _parse_question_options(q)

                cur.execute(
                    """
                    INSERT INTO questions (
                        concept_id, question_text, question_type, correct_answer, is_approved
                    )
                    VALUES (%s, %s, %s, %s, %s)
                    RETURNING question_id
                    """,
                    (int(concept_id), question_text, question_type, correct_answer, is_approved),
                )
                question_id = cur.fetchone()[0]

                cur.executemany(
                    """
                    INSERT INTO question_options (question_id, option_text, is_correct)
                    VALUES (%s, %s, %s)
                    """,
                    [(question_id, opt_text, is_corr) for opt_text, is_corr in options],
                )


def create_quiz(student_id: int, doc_id: int, quiz_type: str) -> int:
    """Create a new quiz session for a student and document. Returns quiz_id."""
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO quizzes (student_id, doc_id, quiz_type)
                VALUES (%s, %s, %s)
                RETURNING quiz_id
                """,
                (student_id, doc_id, quiz_type.strip().lower()),
            )
            return int(cur.fetchone()[0])


def get_quiz_questions(
    student_id: int,
    doc_id: int,
    quiz_type: str,
    limit: int | None = None,
    concept_id: int | None = None,
) -> list[dict[str, Any]]:
    """Return approved questions with options, prioritizing questions not yet answered by the student."""
    _ = quiz_type  # Retained in signature per API contract for caller context.

    with get_connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            query = """
                SELECT
                    q.question_id,
                    q.concept_id,
                    c.concept_name,
                    q.question_text,
                    q.question_type,
                    EXISTS (
                        SELECT 1
                        FROM quiz_answers qa
                        WHERE qa.student_id = %s
                          AND qa.question_id = q.question_id
                    ) AS already_answered
                FROM questions q
                JOIN concepts c ON c.concept_id = q.concept_id
                WHERE c.doc_id = %s
                  AND c.is_approved = TRUE
                  AND q.is_approved = TRUE
            """
            params: list[Any] = [student_id, doc_id]

            if concept_id is not None:
                query += " AND q.concept_id = %s"
                params.append(concept_id)

            query += """
                ORDER BY
                    already_answered ASC,
                    q.question_id ASC
            """
            if limit is not None:
                query += " LIMIT %s"
                params.append(int(limit))

            cur.execute(query, params)
            questions = [dict(row) for row in cur.fetchall()]
            if not questions:
                return []

            question_ids = [q["question_id"] for q in questions]
            cur.execute(
                """
                SELECT option_id, question_id, option_text, is_correct
                FROM question_options
                WHERE question_id = ANY(%s)
                ORDER BY option_id ASC
                """,
                (question_ids,),
            )
            options_by_question: dict[int, list[dict[str, Any]]] = {qid: [] for qid in question_ids}
            for row in cur.fetchall():
                opt = dict(row)
                qid = opt.pop("question_id")
                options_by_question[qid].append(opt)

            for question in questions:
                question["options"] = options_by_question[question["question_id"]]

            return questions


def submit_answer(
    quiz_id: int,
    question_id: int,
    option_id: int,
    confidence: str | None = None,
    student_id: int | None = None,
) -> dict[str, Any]:
    """Validate quiz/student/question/option, record answer with student_id & confidence, and return result."""
    if quiz_id is None or question_id is None or option_id is None:
        raise ValueError("quiz_id, question_id, and option_id are all required.")

    normalized_conf = _normalize_confidence(confidence)

    with get_connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "SELECT doc_id, student_id FROM quizzes WHERE quiz_id = %s",
                (quiz_id,),
            )
            quiz_row = cur.fetchone()
            if not quiz_row:
                raise ValueError(f"Quiz {quiz_id} does not exist.")

            quiz_student_id = int(quiz_row["student_id"])
            if student_id is not None and int(student_id) != quiz_student_id:
                raise ValueError(
                    f"Student {student_id} does not own quiz {quiz_id} "
                    f"(owner student_id={quiz_student_id})."
                )

            cur.execute(
                """
                SELECT c.doc_id
                FROM questions q
                JOIN concepts c ON c.concept_id = q.concept_id
                WHERE q.question_id = %s
                """,
                (question_id,),
            )
            question_row = cur.fetchone()
            if not question_row:
                raise ValueError(f"Question {question_id} does not exist.")
            if question_row["doc_id"] != quiz_row["doc_id"]:
                raise ValueError(
                    f"Question {question_id} (doc_id={question_row['doc_id']}) "
                    f"does not belong to quiz {quiz_id} (doc_id={quiz_row['doc_id']})."
                )

            cur.execute(
                """
                SELECT is_correct
                FROM question_options
                WHERE option_id = %s AND question_id = %s
                """,
                (option_id, question_id),
            )
            option_row = cur.fetchone()
            if not option_row:
                raise ValueError(
                    f"Option {option_id} does not belong to question {question_id}."
                )

            is_correct = bool(option_row["is_correct"])

            cur.execute(
                """
                INSERT INTO quiz_answers (
                    quiz_id, student_id, question_id, selected_option_id, is_correct, confidence
                )
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (quiz_id, question_id) DO UPDATE
                SET student_id         = EXCLUDED.student_id,
                    selected_option_id = EXCLUDED.selected_option_id,
                    is_correct         = EXCLUDED.is_correct,
                    confidence         = EXCLUDED.confidence,
                    answered_at        = NOW()
                RETURNING answer_id, student_id, is_correct
                """,
                (quiz_id, quiz_student_id, question_id, option_id, is_correct, normalized_conf),
            )
            result = cur.fetchone()
            return {
                "answer_id": int(result["answer_id"]),
                "student_id": int(result["student_id"]),
                "is_correct": bool(result["is_correct"]),
            }


def set_margin_note(answer_id: int, note: str) -> None:
    """Attach or update a margin note on a recorded quiz answer."""
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE quiz_answers
                SET margin_note = %s
                WHERE answer_id = %s
                """,
                (note, answer_id),
            )
            if cur.rowcount == 0:
                raise ValueError(f"Answer {answer_id} does not exist.")


def get_student_answers(
    student_id: int | None = None,
    quiz_id: int | None = None,
) -> list[dict[str, Any]]:
    """Return recorded answers with the owning student's ID and name."""
    with get_connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            query = """
                SELECT
                    qa.answer_id,
                    qa.quiz_id,
                    qa.student_id,
                    s.name AS student_name,
                    qz.doc_id,
                    qz.quiz_type,
                    qa.question_id,
                    q.question_text,
                    qa.selected_option_id,
                    qo.option_text AS selected_option_text,
                    qa.is_correct,
                    qa.confidence,
                    qa.margin_note,
                    qa.answered_at
                FROM quiz_answers qa
                JOIN students s ON s.student_id = qa.student_id
                JOIN quizzes qz ON qz.quiz_id = qa.quiz_id
                JOIN questions q ON q.question_id = qa.question_id
                LEFT JOIN question_options qo ON qo.option_id = qa.selected_option_id
                WHERE 1=1
            """
            params: list[Any] = []
            if student_id is not None:
                query += " AND qa.student_id = %s"
                params.append(int(student_id))
            if quiz_id is not None:
                query += " AND qa.quiz_id = %s"
                params.append(int(quiz_id))
            query += " ORDER BY qa.answered_at DESC, qa.answer_id DESC"

            cur.execute(query, params)
            return [dict(row) for row in cur.fetchall()]


def get_mastery(student_id: int, doc_id: int, threshold: float = 70.0) -> list[dict[str, Any]]:
    """Return concept mastery stats for a student and document using the v_concept_mastery view."""
    with get_connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT
                    concept_id,
                    concept_name,
                    attempts,
                    wrong_count,
                    mastery_score
                FROM v_concept_mastery
                WHERE student_id = %s AND doc_id = %s
                ORDER BY concept_id ASC
                """,
                (student_id, doc_id),
            )
            results: list[dict[str, Any]] = []
            for row in cur.fetchall():
                attempts = int(row["attempts"])
                score = float(row["mastery_score"])
                results.append(
                    {
                        "concept_id": int(row["concept_id"]),
                        "concept_name": row["concept_name"],
                        "attempts": attempts,
                        "wrong_count": int(row["wrong_count"]),
                        "mastery_score": score,
                        "status": _compute_mastery_status(attempts, score, float(threshold)),
                    }
                )
            return results


def get_revision_data(student_id: int, doc_id: int, threshold: float = 70.0) -> dict[str, Any]:
    """Build revision booklet payload for Weak concepts and Insufficient concepts with mistakes."""
    with get_connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT doc_id, title, file_path, total_pages
                FROM documents
                WHERE doc_id = %s
                """,
                (doc_id,),
            )
            doc = cur.fetchone()
            if not doc:
                raise ValueError(f"Document {doc_id} does not exist.")

            mastery_list = get_mastery(student_id, doc_id, threshold=threshold)
            target_concepts = [
                m
                for m in mastery_list
                if m["status"] == "Weak" or m["wrong_count"] > 0
            ]
            status_rank = {"Weak": 0, "Insufficient": 1, "Good": 2}
            target_concepts.sort(
                key=lambda m: (status_rank.get(m["status"], 3), m["mastery_score"])
            )

            if not target_concepts:
                return {
                    "doc_id": int(doc["doc_id"]),
                    "title": doc["title"],
                    "file_path": doc["file_path"],
                    "total_pages": int(doc["total_pages"]),
                    "sections": [],
                }

            target_ids = [c["concept_id"] for c in target_concepts]

            cur.execute(
                """
                SELECT block_id, concept_id, block_index, page_num, text, bbox
                FROM content_blocks
                WHERE concept_id = ANY(%s)
                ORDER BY page_num ASC, block_index ASC, block_id ASC
                """,
                (target_ids,),
            )
            blocks_by_concept: dict[int, list[dict[str, Any]]] = {cid: [] for cid in target_ids}
            for row in cur.fetchall():
                block = dict(row)
                cid = block.pop("concept_id")
                blocks_by_concept[cid].append(block)

            cur.execute(
                """
                SELECT
                    q.concept_id,
                    qa.answer_id,
                    qa.student_id,
                    s.name AS student_name,
                    qa.question_id,
                    q.question_text,
                    qa.is_correct,
                    qa.confidence,
                    qa.margin_note,
                    qa.answered_at
                FROM quiz_answers qa
                JOIN students s ON s.student_id = qa.student_id
                JOIN questions q ON q.question_id = qa.question_id
                WHERE qa.student_id = %s
                  AND q.concept_id = ANY(%s)
                  AND (qa.margin_note IS NOT NULL OR qa.is_correct = FALSE)
                ORDER BY qa.answered_at DESC, qa.answer_id DESC
                """,
                (student_id, target_ids),
            )
            notes_by_concept: dict[int, list[dict[str, Any]]] = {cid: [] for cid in target_ids}
            for row in cur.fetchall():
                note_item = dict(row)
                cid = note_item.pop("concept_id")
                notes_by_concept[cid].append(note_item)

            sections = []
            for concept in target_concepts:
                cid = concept["concept_id"]
                sections.append(
                    {
                        **concept,
                        "blocks": blocks_by_concept[cid],
                        "margin_notes": notes_by_concept[cid],
                    }
                )

            return {
                "doc_id": int(doc["doc_id"]),
                "title": doc["title"],
                "file_path": doc["file_path"],
                "total_pages": int(doc["total_pages"]),
                "sections": sections,
            }


def approve(concept_ids: list[int], question_ids: list[int]) -> None:
    """Approve the specified concepts and questions."""
    if not concept_ids and not question_ids:
        return

    with get_connection() as conn:
        with conn.cursor() as cur:
            if concept_ids:
                cur.execute(
                    """
                    UPDATE concepts
                    SET is_approved = TRUE
                    WHERE concept_id = ANY(%s)
                    """,
                    ([int(cid) for cid in concept_ids],),
                )
            if question_ids:
                cur.execute(
                    """
                    UPDATE questions
                    SET is_approved = TRUE
                    WHERE question_id = ANY(%s)
                    """,
                    ([int(qid) for qid in question_ids],),
                )


def get_error_rates(doc_id: int, min_students: int = 5) -> list[dict[str, Any]]:
    """Compute per-concept error rates across students for a document."""
    if int(min_students) < 1:
        raise ValueError("min_students must be at least 1.")

    with get_connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT
                    c.concept_id,
                    c.concept_name,
                    COUNT(DISTINCT qa.student_id)::INTEGER AS student_count,
                    COUNT(qa.answer_id)::INTEGER AS total_answers,
                    SUM(CASE WHEN NOT qa.is_correct THEN 1 ELSE 0 END)::INTEGER AS wrong_answers,
                    ROUND(
                        (
                            SUM(CASE WHEN NOT qa.is_correct THEN 1 ELSE 0 END)::NUMERIC
                            / NULLIF(COUNT(qa.answer_id), 0)
                        ) * 100.0,
                        2
                    ) AS error_rate
                FROM concepts c
                JOIN questions q ON q.concept_id = c.concept_id
                JOIN quiz_answers qa ON qa.question_id = q.question_id
                WHERE c.doc_id = %s
                GROUP BY c.concept_id, c.concept_name
                HAVING COUNT(DISTINCT qa.student_id) >= %s
                ORDER BY error_rate DESC, wrong_answers DESC, c.concept_id ASC
                """,
                (doc_id, int(min_students)),
            )
            return [
                {
                    "concept_id": int(row["concept_id"]),
                    "concept_name": row["concept_name"],
                    "student_count": int(row["student_count"]),
                    "total_answers": int(row["total_answers"]),
                    "wrong_answers": int(row["wrong_answers"]),
                    "error_rate": float(row["error_rate"] or 0.0),
                }
                for row in cur.fetchall()
            ]


def get_before_after(student_id: int, doc_id: int) -> list[dict[str, Any]]:
    """Compare student accuracy per concept before revision vs after revision."""
    with get_connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT
                    c.concept_id,
                    c.concept_name,
                    COUNT(qa.answer_id) FILTER (
                        WHERE qz.quiz_type = ANY(%s)
                    )::INTEGER AS before_attempts,
                    ROUND(
                        (
                            SUM(CASE WHEN qa.is_correct AND qz.quiz_type = ANY(%s) THEN 1 ELSE 0 END)::NUMERIC
                            / NULLIF(COUNT(qa.answer_id) FILTER (WHERE qz.quiz_type = ANY(%s)), 0)
                        ) * 100.0,
                        2
                    ) AS before_score,
                    COUNT(qa.answer_id) FILTER (
                        WHERE qz.quiz_type = ANY(%s)
                    )::INTEGER AS after_attempts,
                    ROUND(
                        (
                            SUM(CASE WHEN qa.is_correct AND qz.quiz_type = ANY(%s) THEN 1 ELSE 0 END)::NUMERIC
                            / NULLIF(COUNT(qa.answer_id) FILTER (WHERE qz.quiz_type = ANY(%s)), 0)
                        ) * 100.0,
                        2
                    ) AS after_score
                FROM concepts c
                LEFT JOIN questions q ON q.concept_id = c.concept_id
                LEFT JOIN (
                    quiz_answers qa
                    JOIN quizzes qz
                        ON qz.quiz_id = qa.quiz_id
                       AND qz.student_id = %s
                       AND qz.doc_id = %s
                ) ON qa.question_id = q.question_id
                WHERE c.doc_id = %s
                GROUP BY c.concept_id, c.concept_name
                ORDER BY c.concept_id ASC
                """,
                (
                    list(BEFORE_QUIZ_TYPES),
                    list(BEFORE_QUIZ_TYPES),
                    list(BEFORE_QUIZ_TYPES),
                    list(AFTER_QUIZ_TYPES),
                    list(AFTER_QUIZ_TYPES),
                    list(AFTER_QUIZ_TYPES),
                    student_id,
                    doc_id,
                    doc_id,
                ),
            )
            results: list[dict[str, Any]] = []
            for row in cur.fetchall():
                before_score = float(row["before_score"]) if row["before_score"] is not None else None
                after_score = float(row["after_score"]) if row["after_score"] is not None else None
                improvement = (
                    round(after_score - before_score, 2)
                    if before_score is not None and after_score is not None
                    else None
                )
                results.append(
                    {
                        "concept_id": int(row["concept_id"]),
                        "concept_name": row["concept_name"],
                        "before_attempts": int(row["before_attempts"]),
                        "before_score": before_score,
                        "after_attempts": int(row["after_attempts"]),
                        "after_score": after_score,
                        "improvement": improvement,
                    }
                )
            return results
