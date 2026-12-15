"""Sidebar navigation and settings for Zatona."""

from __future__ import annotations

import os
import streamlit as st

import db_manager
from ui.notifications import notify_error, notify_success, notify_warning
from ui.services import is_db_connected


def render_sidebar() -> bool:
    """Render the sidebar navigation list and settings, returning use_mock."""
    with st.sidebar:
        st.html(
            '<div style="display:flex;flex-direction:column;gap:0.2rem;padding:0 0.2rem;margin-bottom:0.15rem;">'
            '<div style="font-size:1.7rem;font-weight:800;color:#FFFFFF;'
            'display:flex;align-items:center;gap:0.55rem;line-height:1.2;">'
            '<i class="fa-solid fa-graduation-cap" style="color:#818CF8;"></i>'
            '<span>Zatona</span>'
            "</div>"
            '<div style="font-size:0.85rem;color:#94A3B8;line-height:1.35;">'
            "4-Step AI Study Companion"
            "</div>"
            "</div>"
        )

        if st.session_state.analysis_done and st.session_state.lecture_name:
            st.badge(st.session_state.lecture_name[:26], color="blue")

        st.html(
            '<div style="font-size:0.8rem;text-transform:uppercase;letter-spacing:0.08em;'
            'color:#94A3B8;margin:0.5rem 0 0.15rem 0;padding:0 0.2rem;">Navigation</div>'
        )

        nav_items = [
            ("Home", "Home"),
            ("My Lectures", "1. My Lecture"),
            ("Quizzes", "2. Quiz"),
            ("Smart Learning", "3. Smart Review"),
            ("Revision Booklet", "4. Booklet"),
        ]

        with st.container(key="sidebar_nav_group"):
            for page_name, label in nav_items:
                is_active = st.session_state.page == page_name
                if st.button(
                    label,
                    type="primary" if is_active else "secondary",
                    width="stretch",
                    key=f"nav_{page_name}",
                ):
                    st.session_state.page = page_name
                    st.rerun()

        has_ai_key = any(
            os.getenv(k)
            for k in (
                "GEMINI_API_KEY",
                "GEMINI_API_KEYS",
                "OPENAI_API_KEY",
                "OPENAI_API_KEYS",
                "DEEPSEEK_API_KEY",
                "DEEPSEEK_API_KEYS",
                "XAI_API_KEY",
                "XAI_API_KEYS",
            )
        )

        with st.expander("Settings & Database", expanded=False):
            use_mock = st.checkbox(
                "Use Mock Mode",
                value=not has_ai_key,
                help=(
                    "Mock Mode uses sample AI results without requiring "
                    "an API key. Turn it off to use real AI."
                ),
            )

            if use_mock:
                st.badge("Demo Mode", color="orange")
            else:
                active_chain = os.getenv("AI_PROVIDER_CHAIN", "gemini")
                active_model = (
                    (os.getenv("OPENAI_MODEL") or os.getenv("GEMINI_MODEL", "default"))
                    .split(",")[0]
                    .strip()
                )
                st.badge(f"{active_chain}: {active_model}", color="green")

            st.caption("Database (PostgreSQL)")
            if is_db_connected():
                st.badge("PostgreSQL Connected", color="green")
                try:
                    students = db_manager.get_students()
                except Exception:
                    students = []

                if students:
                    student_labels = {
                        f"{s['name']} (#{s['student_id']})": int(s["student_id"])
                        for s in students
                    }
                    selected_label = st.selectbox(
                        "Active Student",
                        list(student_labels.keys()),
                        key="sidebar_student_select",
                    )
                    st.session_state.student_id = student_labels[selected_label]
                else:
                    st.session_state.student_id = None
                    notify_warning("No students found. Initialize DB below.")
            else:
                st.badge("Session Mode (DB Offline)", color="orange")

            if st.button("Initialize DB", key="init_db_btn", width="stretch"):
                try:
                    db_manager.init_db()
                    notify_success("Database initialized from database.sql!", toast=True, inline=False)
                    st.rerun()
                except Exception as exc:
                    notify_error("Could not initialize the database", exc=exc)

    return use_mock
