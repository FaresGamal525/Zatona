"""Zatona — Adaptive PDF Compiler & AI Learning Assistant (Streamlit Entrypoint)."""

from __future__ import annotations

from pathlib import Path
from dotenv import load_dotenv
import streamlit as st

load_dotenv(Path(__file__).resolve().parent / ".env", override=True)

st.set_page_config(
    page_title="Zatona | AI Learning",
    page_icon="🎓",
    layout="wide",
)

from ui.state import init_session_state
from ui.styles import inject_styles
from ui.notifications import render_toasts
from ui.sidebar import render_sidebar
from ui.page_home import render_home_page
from ui.page_lectures import render_lectures_page
from ui.page_quiz import render_quiz_page
from ui.page_smart_review import render_smart_review_page
from ui.page_booklet import render_booklet_page

init_session_state()
inject_styles()
use_mock = render_sidebar()

PAGE_ROUTES = {
    "Home": lambda: render_home_page(use_mock),
    "My Lectures": lambda: render_lectures_page(use_mock),
    "Quizzes": lambda: render_quiz_page(use_mock),
    "Smart Learning": render_smart_review_page,
    "Revision Booklet": render_booklet_page,
}

PAGE_ROUTES.get(st.session_state.page, PAGE_ROUTES["Home"])()
render_toasts()
