"""FontAwesome styling and shared UI components for Zatona."""

from __future__ import annotations

from pathlib import Path
import streamlit as st

from ui.notifications import inject_notification_styles, notify_warning


def inject_styles() -> None:
    """Inject FontAwesome and clean layout styles via st.html (never rendered as text)."""
    st.html(
        """
        <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.5.2/css/all.min.css" />
        <style>
        html {
            font-size: 18.5px !important;
        }
        .block-container {
            max-width: 1360px !important;
            padding-top: 1.75rem !important;
            padding-bottom: 2.75rem !important;
            padding-left: 2.5rem !important;
            padding-right: 2.5rem !important;
        }
        [data-testid="stSidebar"] {
            min-width: 17.5rem !important;
            max-width: 20rem !important;
        }
        [data-testid="stSidebarUserContent"] {
            padding: 1.25rem 1rem 1.5rem 1rem !important;
        }
        [data-testid="stSidebarUserContent"] [data-testid="stVerticalBlock"] {
            gap: 0.45rem !important;
        }
        [data-testid="stSidebar"] [data-testid="stElementContainer"] {
            width: 100% !important;
            margin: 0 !important;
        }
        [data-testid="stSidebar"] .st-key-sidebar_nav_group [data-testid="stVerticalBlock"] {
            gap: 0.3rem !important;
        }
        @media (max-width: 1280px) {
            html {
                font-size: 16.5px !important;
            }
            .block-container {
                padding-left: 1.5rem !important;
                padding-right: 1.5rem !important;
            }
        }
        [data-testid="stSidebar"] [class*="st-key-nav_"],
        [data-testid="stSidebar"] [class*="st-key-nav_"] > div,
        [data-testid="stSidebar"] [class*="st-key-nav_"] [data-testid="stButton"] {
            width: 100% !important;
            margin: 0 !important;
        }
        [data-testid="stSidebar"] [class*="st-key-nav_"] button {
            width: 100% !important;
            min-height: 2.5rem !important;
            display: flex !important;
            align-items: center !important;
            justify-content: flex-start !important;
            text-align: left !important;
            padding: 0.6rem 0.95rem !important;
            border-radius: 0.6rem !important;
            font-weight: 500 !important;
            border: 1px solid transparent !important;
            box-sizing: border-box !important;
            background: transparent !important;
            color: #CBD5E1 !important;
            margin: 0 !important;
        }
        [data-testid="stSidebar"] [class*="st-key-nav_"] button:hover {
            background: rgba(255, 255, 255, 0.08) !important;
            color: #FFFFFF !important;
        }
        [data-testid="stSidebar"] [class*="st-key-nav_"] button[kind="primary"],
        [data-testid="stSidebar"] [class*="st-key-nav_"] button[data-testid="stBaseButton-primary"] {
            background: #4F46E5 !important;
            color: #FFFFFF !important;
            font-weight: 600 !important;
        }
        [data-testid="stSidebar"] [class*="st-key-nav_"] button [data-testid="stMarkdownContainer"] {
            width: 100% !important;
            text-align: left !important;
            display: flex !important;
            align-items: center !important;
        }
        [data-testid="stSidebar"] [class*="st-key-nav_"] button p {
            margin: 0 !important;
            width: 100% !important;
            text-align: left !important;
            line-height: 1.35 !important;
            font-size: 0.98rem !important;
        }
        [data-testid="stSidebar"] [data-testid="stExpander"] {
            width: 100% !important;
            margin-top: 0.5rem !important;
        }
        .fa-title {
            display: flex;
            align-items: center;
            gap: 0.65rem;
            font-size: 2.05rem;
            font-weight: 800;
            margin: 0.3rem 0 0.35rem 0;
        }
        .fa-card-title {
            display: flex;
            align-items: center;
            gap: 0.55rem;
            font-size: 1.22rem;
            font-weight: 700;
            margin-bottom: 0.45rem;
        }
        .fa-card-title i, .fa-title i {
            color: #4F46E5;
        }
        .ba-grid {
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(17.5rem, 1fr));
            gap: 0.85rem;
            margin: 0.65rem 0 1.25rem 0;
        }
        .ba-card {
            background: #FFFFFF;
            border: 1px solid #E2E8F0;
            border-radius: 0.75rem;
            padding: 0.95rem 1.1rem;
            box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04);
        }
        .ba-card-top {
            display: flex;
            align-items: flex-start;
            justify-content: space-between;
            gap: 0.6rem;
            margin-bottom: 0.8rem;
        }
        .ba-concept {
            font-size: 0.98rem;
            font-weight: 700;
            color: #0F172A;
            line-height: 1.35;
        }
        .ba-pill {
            display: inline-flex;
            align-items: center;
            gap: 0.25rem;
            font-size: 0.78rem;
            font-weight: 700;
            padding: 0.2rem 0.6rem;
            border-radius: 999px;
            white-space: nowrap;
            flex-shrink: 0;
        }
        .ba-pill-up {
            background: #DCFCE7;
            color: #15803D;
        }
        .ba-pill-down {
            background: #FEE2E2;
            color: #B91C1C;
        }
        .ba-pill-flat {
            background: #F1F5F9;
            color: #475569;
        }
        .ba-pill-pending {
            background: #EEF2FF;
            color: #4338CA;
        }
        .ba-rows {
            display: flex;
            flex-direction: column;
            gap: 0.55rem;
        }
        .ba-row {
            display: grid;
            grid-template-columns: 3.4rem 1fr 3.6rem;
            align-items: center;
            gap: 0.6rem;
        }
        .ba-label {
            font-size: 0.82rem;
            font-weight: 600;
            color: #64748B;
        }
        .ba-track {
            height: 0.55rem;
            background: #F1F5F9;
            border-radius: 999px;
            overflow: hidden;
        }
        .ba-fill {
            height: 100%;
            border-radius: 999px;
        }
        .ba-fill-before {
            background: #94A3B8;
        }
        .ba-fill-after-good {
            background: #10B981;
        }
        .ba-fill-after-mid {
            background: #4F46E5;
        }
        .ba-fill-after-low {
            background: #F59E0B;
        }
        .ba-val {
            font-size: 0.84rem;
            font-weight: 700;
            color: #0F172A;
            text-align: right;
            font-variant-numeric: tabular-nums;
        }
        </style>
        """
    )
    inject_notification_styles()


def show_journey_stepper() -> None:
    """Render the 4-step progress bar across workflow pages."""
    steps = [
        ("My Lectures", "1. Lecture", st.session_state.analysis_done),
        ("Quizzes", "2. Quiz", bool(st.session_state.quiz_results)),
        ("Smart Learning", "3. Smart Review", bool(st.session_state.heatmap_paths)),
        ("Revision Booklet", "4. Booklet", bool(st.session_state.compiled_pdf_path)),
    ]

    cols = st.columns(4)
    for col, (page_key, label, is_done) in zip(cols, steps):
        is_current = st.session_state.page == page_key
        with col:
            if is_current:
                st.button(
                    label,
                    type="primary",
                    width="stretch",
                    key=f"stepper_{page_key}",
                )
            else:
                btn_label = f"✓ {label}" if is_done else label
                if st.button(
                    btn_label,
                    type="secondary",
                    width="stretch",
                    key=f"stepper_{page_key}",
                ):
                    st.session_state.page = page_key
                    st.rerun()


def show_concepts() -> None:
    """Render extracted concepts with summaries, source text, and optional crops."""
    concepts = st.session_state.concepts
    if not concepts:
        notify_warning("No concepts found.")
        return

    st.subheader("Extracted Concepts")
    for concept in concepts:
        pages = concept.get("pages", [])
        page_text = ", ".join(str(p) for p in pages) if pages else "Unknown"
        with st.expander(
            f"{concept.get('concept_name', 'Concept')} | Page(s): {page_text}"
        ):
            st.write(concept.get("summary") or "No summary available.")
            st.markdown("**Lecture Content:**")
            st.write(concept.get("context_text") or "No source text available.")

            concept_id = concept.get("concept_id")
            crop_path = st.session_state.concept_crops.get(concept_id)
            if crop_path and Path(crop_path).exists():
                st.image(
                    crop_path,
                    caption=f"PDF Snippet - {concept.get('concept_name', 'Concept')}",
                )
