from __future__ import annotations

import json
from pathlib import Path
from typing import Any


DEMO_STUDENTS: list[dict[str, Any]] = [
    {
        "full_name": "Demo Student 1 (Youssef)",
        "email": "demo.student1@example.com",
        "label": "demo data",
    },
    {
        "full_name": "Demo Student 2 (Mariam)",
        "email": "demo.student2@example.com",
        "label": "demo data",
    },
    {
        "full_name": "Demo Student 3 (Karim)",
        "email": "demo.student3@example.com",
        "label": "demo data",
    },
    {
        "full_name": "Demo Student 4 (Nour)",
        "email": "demo.student4@example.com",
        "label": "demo data",
    },
    {
        "full_name": "Demo Student 5 (Salma)",
        "email": "demo.student5@example.com",
        "label": "demo data",
    },
]

DEMO_DOCUMENT: dict[str, Any] = {
    "title": "Demo Lecture - Database & AI Fundamentals",
    "file_path": "storage/uploads/demo_lecture.pdf",
    "total_pages": 6,
    "label": "demo data",
}

DEMO_CONCEPTS: list[dict[str, Any]] = [
    {
        "concept_id": 1,
        "concept_name": "Database Normalization",
        "summary": "Organizing tables and columns to reduce redundancy and improve data integrity.",
        "block_indices": [0, 1],
        "is_approved": True,
    },
    {
        "concept_id": 2,
        "concept_name": "Indexing and Query Optimization",
        "summary": "Using indexes and execution plans to speed up read queries.",
        "block_indices": [2, 3],
        "is_approved": True,
    },
    {
        "concept_id": 3,
        "concept_name": "Transactions and ACID Properties",
        "summary": "Ensuring atomicity, consistency, isolation, and durability across operations.",
        "block_indices": [4, 5],
        "is_approved": True,
    },
]

DEMO_QUESTIONS: list[dict[str, Any]] = [
    {
        "question_id": 101,
        "concept_id": 1,
        "question": "What is the primary goal of database normalization?",
        "options": [
            "Reduce data redundancy and anomalies",
            "Disable foreign key constraints",
            "Duplicate rows across all tables",
            "Replace primary keys with text",
        ],
        "correct_index": 0,
        "is_approved": True,
    },
    {
        "question_id": 102,
        "concept_id": 1,
        "question": "Which normal form removes transitive dependencies?",
        "options": [
            "First Normal Form (1NF)",
            "Second Normal Form (2NF)",
            "Third Normal Form (3NF)",
            "Denormalized Form",
        ],
        "correct_index": 2,
        "is_approved": True,
    },
    {
        "question_id": 201,
        "concept_id": 2,
        "question": "When does an index usually help the most?",
        "options": [
            "Frequent selective lookups and joins",
            "Storing large binary video files",
            "Avoiding WHERE clauses completely",
            "Deleting all indexes on every table",
        ],
        "correct_index": 0,
        "is_approved": True,
    },
    {
        "question_id": 301,
        "concept_id": 3,
        "question": "Which ACID property guarantees all-or-nothing execution?",
        "options": [
            "Durability",
            "Atomicity",
            "Isolation",
            "Scalability",
        ],
        "correct_index": 1,
        "is_approved": True,
    },
]

# Sample quiz answers across the 5 demo students to cover mastery & error-rate cases:
# - Student 1: weak on concept 1, good on concept 2
# - Student 2: insufficient data (2 answers) on concept 1, untested on concept 3
# - Students 3, 4, 5: mixed first answers for class heatmap / error rate testing
DEMO_QUIZ_ANSWERS: list[dict[str, Any]] = [
    # Student 1 (index 0)
    {"student_email": "demo.student1@example.com", "question_id": 101, "selected_index": 2, "confidence": "sure"},
    {"student_email": "demo.student1@example.com", "question_id": 102, "selected_index": 1, "confidence": "unsure"},
    {"student_email": "demo.student1@example.com", "question_id": 101, "selected_index": 0, "confidence": "sure"},
    {"student_email": "demo.student1@example.com", "question_id": 201, "selected_index": 0, "confidence": "sure"},
    {"student_email": "demo.student1@example.com", "question_id": 201, "selected_index": 0, "confidence": "sure"},
    {"student_email": "demo.student1@example.com", "question_id": 201, "selected_index": 0, "confidence": "unsure"},
    # Student 2 (index 1) -> 2 answers on concept 1 ("insufficient data"), none on concept 3 ("untested")
    {"student_email": "demo.student2@example.com", "question_id": 101, "selected_index": 0, "confidence": "sure"},
    {"student_email": "demo.student2@example.com", "question_id": 102, "selected_index": 1, "confidence": "guess"},
    # Student 3 (index 2)
    {"student_email": "demo.student3@example.com", "question_id": 101, "selected_index": 2, "confidence": "sure"},
    {"student_email": "demo.student3@example.com", "question_id": 201, "selected_index": 0, "confidence": "sure"},
    {"student_email": "demo.student3@example.com", "question_id": 301, "selected_index": 1, "confidence": "sure"},
    # Student 4 (index 3)
    {"student_email": "demo.student4@example.com", "question_id": 101, "selected_index": 0, "confidence": "unsure"},
    {"student_email": "demo.student4@example.com", "question_id": 201, "selected_index": 1, "confidence": "guess"},
    {"student_email": "demo.student4@example.com", "question_id": 301, "selected_index": 0, "confidence": "sure"},
    # Student 5 (index 4)
    {"student_email": "demo.student5@example.com", "question_id": 101, "selected_index": 2, "confidence": "sure"},
    {"student_email": "demo.student5@example.com", "question_id": 201, "selected_index": 0, "confidence": "sure"},
    {"student_email": "demo.student5@example.com", "question_id": 301, "selected_index": 1, "confidence": "unsure"},
]


def get_demo_bundle() -> dict[str, Any]:
    """Return the complete 'demo data' class bundle for 5 students."""
    return {
        "label": "demo data",
        "students": DEMO_STUDENTS,
        "document": DEMO_DOCUMENT,
        "concepts": DEMO_CONCEPTS,
        "questions": DEMO_QUESTIONS,
        "answers": DEMO_QUIZ_ANSWERS,
    }


def save_demo_json(output_path: str | Path = "storage/outputs/demo_data.json") -> Path:
    """Save the demo data bundle to a JSON backup file."""
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(get_demo_bundle(), indent=2, ensure_ascii=False), encoding="utf-8")
    return path


if __name__ == "__main__":
    saved_path = save_demo_json()
    bundle = get_demo_bundle()
    print(f"Label: {bundle['label']}")
    print(f"Students count: {len(bundle['students'])}")
    print(f"Concepts count: {len(bundle['concepts'])}")
    print(f"Questions count: {len(bundle['questions'])}")
    print(f"Answers count: {len(bundle['answers'])}")
    print(f"Saved JSON to: {saved_path}")