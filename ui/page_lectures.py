"""Step 1: My Lectures page for uploading or loading saved PDFs."""

from __future__ import annotations

import streamlit as st

import db_manager
from ui.notifications import notify_error, notify_info, notify_success
from ui.services import analyze_lecture, is_db_connected, load_document_from_db
from ui.state import reset_lecture
from ui.styles import show_concepts, show_journey_stepper


def render_lectures_page(use_mock: bool) -> None:
    """Render Step 1: upload a new PDF or load a saved lecture from PostgreSQL."""
    show_journey_stepper()
    st.html('<h1 class="fa-title"><i class="fa-solid fa-book-open"></i> Step 1: My Lectures</h1>')
    st.caption("Upload a new lecture PDF or load a previously analyzed lecture.")

    tab_upload, tab_saved = st.tabs(["Upload New PDF", "Saved Lectures"])

    with tab_upload:
        uploaded_file = st.file_uploader(
            "Upload a lecture PDF",
            type=["pdf"],
            key="lectures_upload",
        )
        if uploaded_file:
            if st.button("Analyze This Lecture", type="primary", key="lectures_analyze"):
                with st.spinner("Analyzing your lecture..."):
                    try:
                        if analyze_lecture(uploaded_file, use_mock=use_mock):
                            notify_success("Lecture processed successfully!", toast=True, inline=False)
                            st.rerun()
                    except Exception as exc:
                        notify_error("Could not analyze the lecture", exc=exc)

    with tab_saved:
        if is_db_connected():
            try:
                saved_docs = db_manager.get_documents()
            except Exception:
                saved_docs = []

            if saved_docs:
                doc_options = {
                    f"#{d['doc_id']} — {d['title']} ({d['total_pages']} pages)": d
                    for d in saved_docs
                }
                selected_doc_label = st.selectbox(
                    "Choose a saved lecture:",
                    list(doc_options.keys()),
                    key="saved_doc_select",
                )
                if st.button(
                    "Load Selected Lecture",
                    type="primary",
                    key="load_saved_doc_btn",
                ):
                    load_document_from_db(doc_options[selected_doc_label])
                    notify_success("Lecture loaded from PostgreSQL!", toast=True, inline=False)
                    st.rerun()
            else:
                notify_info("No saved lectures found in the database yet.")
        else:
            notify_info("Connect PostgreSQL in Settings to browse saved lectures.")

    if st.session_state.analysis_done:
        with st.container(border=True):
            st.markdown(f"**Active Lecture:** {st.session_state.lecture_name}")
            with st.grid(2):
                st.metric("Pages", st.session_state.total_pages, border=True)
                st.metric("Concepts", len(st.session_state.concepts), border=True)

            with st.container(
                horizontal=True,
                horizontal_alignment="distribute",
                vertical_alignment="center",
            ):
                if st.button(
                    "Continue to Step 2: Take Quiz →",
                    type="primary",
                    width="content",
                    key="lectures_next_quiz",
                ):
                    st.session_state.page = "Quizzes"
                    st.rerun()
                if st.button(
                    "Clear Lecture",
                    width="content",
                    key="clear_lecture_btn",
                ):
                    reset_lecture()
                    st.rerun()

        show_concepts()
