"""Step 4: Revision Booklet PDF compilation and download page."""

from __future__ import annotations

from pathlib import Path
import streamlit as st

from pdf_slicer import OUTPUTS_DIR
from ui.notifications import notify_error, notify_success, notify_warning
from ui.services import build_study_guide_data
from ui.styles import show_concepts, show_journey_stepper


def render_booklet_page() -> None:
    """Render Step 4: configure, generate, and download the revision PDF booklet."""
    show_journey_stepper()
    st.html('<h1 class="fa-title"><i class="fa-solid fa-file-pdf"></i> Step 4: Revision Booklet</h1>')
    st.caption("Generate your personalized Arabic RTL PDF study guide with snippets and margin notes.")

    if not st.session_state.analysis_done:
        notify_warning("Please upload and analyze a lecture in Step 1 first.")
        if st.button("← Go to Step 1: My Lectures", type="primary", key="booklet_go_step1"):
            st.session_state.page = "My Lectures"
            st.rerun()
        return

    tab_gen, tab_concepts = st.tabs(
        ["Generate Booklet", f"Included Concepts ({len(st.session_state.concepts)})"]
    )

    with tab_gen:
        with st.container(border=True):
            st.subheader("Booklet Settings")
            default_title = (
                f"ملخص مراجعة: {Path(st.session_state.lecture_name or 'Lecture').stem}"
            )
            booklet_title = st.text_input(
                "Booklet Title",
                value=default_title,
                key="booklet_title",
            )
            booklet_subtitle = st.text_input(
                "Subtitle",
                value="ملخص ذكي مولّد تلقائياً من المحاضرة",
                key="booklet_subtitle",
            )
            course_name = st.text_input(
                "Course Name",
                value="Zatona Study Guide",
                key="booklet_course",
            )

            with st.container(horizontal=True, gap="large"):
                include_crops = st.checkbox(
                    "Include PDF Snippets",
                    value=True,
                    key="booklet_include_crops",
                )
                include_margin_notes = st.checkbox(
                    "Include AI Margin Notes",
                    value=True,
                    key="booklet_include_notes",
                )

            with st.container(horizontal=True, vertical_alignment="center"):
                if st.button(
                    "Generate Revision Booklet PDF",
                    type="primary",
                    width="content",
                    key="compile_booklet_btn",
                ):
                    with st.spinner("Slicing PDF snippets and compiling study guide..."):
                        try:
                            from pdf_compiler import compile_study_guide_pdf

                            data = build_study_guide_data(
                                title=booklet_title,
                                subtitle=booklet_subtitle,
                                course_name=course_name,
                                include_crops=include_crops,
                                include_margin_notes=include_margin_notes,
                            )
                            OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
                            stem = Path(st.session_state.lecture_name or "lecture").stem.replace(" ", "_")
                            output_pdf = OUTPUTS_DIR / f"{stem}_study_guide.pdf"
                            compiled_path = compile_study_guide_pdf(data, output_pdf)
                            st.session_state.compiled_pdf_path = str(compiled_path)
                            notify_success(
                                f"Revision Booklet generated: **{compiled_path.name}**",
                                title="Booklet Ready",
                                toast=True,
                            )
                        except OSError as exc:
                            notify_error(
                                "PDF renderer is unavailable on this machine",
                                title="PDF Renderer Unavailable",
                                exc=exc,
                                toast=True,
                            )
                        except Exception as exc:
                            notify_error(
                                "Could not compile the revision booklet PDF",
                                exc=exc,
                                toast=True,
                            )

                compiled_pdf = st.session_state.compiled_pdf_path
                if compiled_pdf and Path(compiled_pdf).exists():
                    with open(compiled_pdf, "rb") as pdf_file:
                        st.download_button(
                            label="Download PDF",
                            data=pdf_file.read(),
                            file_name=Path(compiled_pdf).name,
                            mime="application/pdf",
                            type="secondary",
                            width="content",
                            key="download_booklet_btn",
                        )

    with tab_concepts:
        show_concepts()
