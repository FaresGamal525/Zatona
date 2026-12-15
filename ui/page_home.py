"""Home dashboard page for Zatona."""

from __future__ import annotations

import streamlit as st

from ui.notifications import notify_error, notify_success
from ui.services import analyze_lecture
from ui.styles import show_concepts


def render_home_page(use_mock: bool) -> None:
    """Render the Home hero banner, dashboard cards, and quick PDF upload."""
    st.html(
        """
        <div style="
            background: linear-gradient(135deg, #1E1B4B 0%, #3730A3 55%, #2563EB 100%);
            padding: 2.25rem 2.5rem;
            border-radius: 1.1rem;
            margin-bottom: 1.4rem;
            box-shadow: 0 10px 25px -5px rgba(37, 99, 235, 0.25);
        ">
            <div style="
                display: inline-block;
                background: rgba(255, 255, 255, 0.16);
                color: #E0E7FF;
                padding: 0.3rem 0.85rem;
                border-radius: 999px;
                font-size: 0.88rem;
                font-weight: 600;
                margin-bottom: 0.65rem;
            "><i class="fa-solid fa-sparkles"></i> Adaptive PDF &amp; AI Study Platform</div>
            <h1 style="color: #FFFFFF; font-size: 2.15rem; font-weight: 800; margin: 0 0 0.55rem 0;">
                Welcome to Zatona
            </h1>
            <p style="color: #E0E7FF; font-size: 1.02rem; margin: 0;">
                Turn any lecture PDF into structured concepts, adaptive quizzes, error heatmaps, and a tailored revision booklet.
            </p>
        </div>
        """
    )

    st.subheader("Your Learning Dashboard")
    col1, col2, col3 = st.columns(3)

    with col1:
        with st.container(border=True, height="stretch"):
            st.html('<div class="fa-card-title"><i class="fa-solid fa-book-open"></i> My Lectures</div>')
            st.write("Upload lecture PDFs or load saved courses from PostgreSQL.")
            if st.button("Open My Lectures →", width="stretch", key="home_card_lectures"):
                st.session_state.page = "My Lectures"
                st.rerun()

    with col2:
        with st.container(border=True, height="stretch"):
            st.html('<div class="fa-card-title"><i class="fa-solid fa-circle-question"></i> Adaptive Quizzes</div>')
            st.write("Test your understanding with confidence tracking and AI margin notes.")
            if st.button("Open Quizzes →", width="stretch", key="home_card_quizzes"):
                st.session_state.page = "Quizzes"
                st.rerun()

    with col3:
        with st.container(border=True, height="stretch"):
            st.html('<div class="fa-card-title"><i class="fa-solid fa-chart-line"></i> Smart Learning</div>')
            st.write("Review prioritized mistakes, mastery stats, and PDF error heatmaps.")
            if st.button("Open Smart Learning →", width="stretch", key="home_card_smart"):
                st.session_state.page = "Smart Learning"
                st.rerun()

    st.subheader("Quick Start: Upload a Lecture")
    uploaded_file = st.file_uploader(
        "Choose your lecture PDF",
        type=["pdf"],
        key="home_upload",
    )

    if uploaded_file:
        if st.button("Analyze Lecture", type="primary", key="home_analyze"):
            with st.spinner("Extracting PDF content and analyzing concepts..."):
                try:
                    if analyze_lecture(uploaded_file, use_mock=use_mock):
                        notify_success("Your lecture was analyzed successfully!", toast=True, inline=False)
                        st.rerun()
                except Exception as exc:
                    notify_error("Could not analyze the lecture", exc=exc)

    if st.session_state.analysis_done:
        with st.container(border=True):
            notify_success(f"Ready: **{st.session_state.lecture_name}**", title="Lecture Ready")
            with st.grid(2):
                st.metric("Total Pages", st.session_state.total_pages, border=True)
                st.metric("Extracted Concepts", len(st.session_state.concepts), border=True)

            if st.button(
                "Continue to Step 2: Take Quiz →",
                type="primary",
                width="content",
                key="home_next_quiz",
            ):
                st.session_state.page = "Quizzes"
                st.rerun()

        show_concepts()
