"""FontAwesome styling and shared UI components for Zatona."""

from __future__ import annotations

from pathlib import Path
import streamlit as st


def inject_styles() -> None:
    """Inject FontAwesome and clean layout styles via st.html (never rendered as text)."""
    st.html(
        """
        <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.5.2/css/all.min.css" />
        <style>
        .block-container {
            max-width: 1140px;
            padding-top: 1.5rem !important;
            padding-bottom: 2.5rem !important;
            padding-left: 2.25rem !important;
            padding-right: 2.25rem !important;
        }
        [data-testid="stSidebar"] [class*="st-key-nav_"] button {
            justify-content: flex-start !important;
            text-align: left !important;
            padding: 0.55rem 0.9rem !important;
            border-radius: 0.55rem !important;
            font-weight: 500 !important;
            border: none !important;
            background: transparent !important;
            color: #CBD5E1 !important;
        }
        [data-testid="stSidebar"] [class*="st-key-nav_"] button:hover {
            background: rgba(255, 255, 255, 0.08) !important;
            color: #FFFFFF !important;
        }
        [data-testid="stSidebar"] [class*="st-key-nav_"] button[kind="primary"] {
            background: #4F46E5 !important;
            color: #FFFFFF !important;
            font-weight: 600 !important;
        }
        [data-testid="stSidebar"] [class*="st-key-nav_"] button p {
            margin: 0 !important;
            font-size: 0.95rem !important;
        }
        .fa-title {
            display: flex;
            align-items: center;
            gap: 0.6rem;
            font-size: 1.9rem;
            font-weight: 800;
            margin: 0.25rem 0 0.25rem 0;
        }
        .fa-card-title {
            display: flex;
            align-items: center;
            gap: 0.5rem;
            font-size: 1.15rem;
            font-weight: 700;
            margin-bottom: 0.4rem;
        }
        .fa-card-title i, .fa-title i {
            color: #4F46E5;
        }
        </style>
        """
    )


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
        st.warning("No concepts found.")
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
