"""Session state initialization and state helpers for Zatona."""

from __future__ import annotations

import streamlit as st

SESSION_DEFAULTS: dict[str, object] = {
    "page": "Home",
    "student_id": None,
    "doc_id": None,
    "quiz_id": None,
    "lecture_name": None,
    "pdf_path": None,
    "total_pages": 0,
    "blocks": [],
    "concepts": [],
    "concept_crops": {},
    "questions": [],
    "quiz_generated": False,
    "quiz_page": 0,
    "smart_concepts_page": 0,
    "smart_mastery_page": 0,
    "smart_ba_page": 0,
    "quiz_answers": {},
    "quiz_results": {},
    "db_quiz_results": {},
    "compiled_pdf_path": None,
    "heatmap_paths": {},
    "analysis_done": False,
}


def init_session_state() -> None:
    """Populate missing session_state keys with defaults."""
    for key, value in SESSION_DEFAULTS.items():
        if key not in st.session_state:
            st.session_state[key] = value


def reset_lecture() -> None:
    """Clear the active lecture, quiz, and output state."""
    st.session_state.doc_id = None
    st.session_state.quiz_id = None
    st.session_state.lecture_name = None
    st.session_state.pdf_path = None
    st.session_state.total_pages = 0
    st.session_state.blocks = []
    st.session_state.concepts = []
    st.session_state.concept_crops = {}
    st.session_state.questions = []
    st.session_state.quiz_generated = False
    st.session_state.quiz_page = 0
    st.session_state.smart_concepts_page = 0
    st.session_state.smart_mastery_page = 0
    st.session_state.smart_ba_page = 0
    st.session_state.quiz_answers = {}
    st.session_state.quiz_results = {}
    st.session_state.db_quiz_results = {}
    st.session_state.compiled_pdf_path = None
    st.session_state.heatmap_paths = {}
    st.session_state.analysis_done = False


def all_quiz_results() -> list[dict]:
    """Return active quiz results merged with any historical DB quiz results."""
    return list(st.session_state.quiz_results.values()) + list(
        st.session_state.db_quiz_results.values()
    )


def get_concept_context(concept_id) -> str:
    """Return source context_text for a given concept_id."""
    for concept in st.session_state.concepts:
        if concept.get("concept_id") == concept_id:
            return concept.get("context_text", "")
    return ""


def get_concept_name(concept_id) -> str:
    """Return concept_name for a given concept_id."""
    for concept in st.session_state.concepts:
        if concept.get("concept_id") == concept_id:
            return concept.get("concept_name", "Concept")
    return "Concept"
