"""Step 3: Smart Review page with mastery status, prioritized mistakes, and PDF heatmap."""

from __future__ import annotations

from pathlib import Path
import streamlit as st

import db_manager
from ai_engine import confidence_priority, sort_by_confidence_priority
from pdf_slicer import OUTPUTS_DIR, render_heatmap
from ui.services import compute_concept_error_rates, is_db_connected
from ui.state import all_quiz_results
from ui.styles import show_journey_stepper


def render_smart_review_page() -> None:
    """Render Step 3: mastery metrics, prioritized mistakes queue, and PDF heatmap."""
    show_journey_stepper()
    st.html('<h1 class="fa-title"><i class="fa-solid fa-chart-line"></i> Step 3: Smart Review</h1>')
    st.caption("See your weak concepts, prioritized mistakes, and visual PDF error heatmap.")

    if not st.session_state.analysis_done:
        st.warning("Please upload and analyze a lecture in Step 1 first.")
        if st.button("← Go to Step 1: My Lectures", type="primary", key="smart_go_step1"):
            st.session_state.page = "My Lectures"
            st.rerun()
        return

    error_rates = compute_concept_error_rates()
    combined_results = all_quiz_results()

    with st.grid(3):
        st.metric("Lecture", (st.session_state.lecture_name or "")[:20], border=True)
        st.metric("Concepts", len(st.session_state.concepts), border=True)
        st.metric("Recorded Answers", len(combined_results), border=True)

    tab_mastery, tab_queue, tab_heatmap = st.tabs(
        ["Mastery & Progress", "Prioritized Mistakes", "PDF Error Heatmap"]
    )

    with tab_mastery:
        if (
            is_db_connected()
            and st.session_state.student_id
            and st.session_state.doc_id
        ):
            try:
                mastery_rows = db_manager.get_mastery(
                    st.session_state.student_id,
                    st.session_state.doc_id,
                )
                if mastery_rows:
                    st.subheader("Database Mastery Status")
                    for m in mastery_rows:
                        with st.container(border=True):
                            with st.container(
                                horizontal=True,
                                horizontal_alignment="distribute",
                                vertical_alignment="center",
                            ):
                                st.markdown(f"**{m['concept_name']}**")
                                status = m["status"]
                                color = (
                                    "green"
                                    if status == "Good"
                                    else ("red" if status == "Weak" else "orange")
                                )
                                st.badge(status, color=color)
                            st.caption(
                                f"Score: {m['mastery_score']:.1f}% | Attempts: {m['attempts']}"
                            )

                before_after = db_manager.get_before_after(
                    st.session_state.student_id,
                    st.session_state.doc_id,
                )
                if before_after:
                    st.subheader("Before vs After Revision")
                    for ba in before_after:
                        b_score = ba.get("before_score")
                        a_score = ba.get("after_score")
                        imp = ba.get("improvement")
                        b_txt = f"{b_score:.1f}%" if b_score is not None else "N/A"
                        a_txt = f"{a_score:.1f}%" if a_score is not None else "N/A"
                        imp_txt = f" ({imp:+.1f}%)" if imp is not None else ""
                        st.write(
                            f"**{ba['concept_name']}** — Before: {b_txt} → After: {a_txt}{imp_txt}"
                        )
            except Exception:
                pass

        st.subheader("Concepts Error Overview")
        for concept in st.session_state.concepts:
            cid = concept.get("concept_id")
            rate = error_rates.get(cid)
            with st.container(border=True):
                with st.container(
                    horizontal=True,
                    horizontal_alignment="distribute",
                    vertical_alignment="center",
                ):
                    st.markdown(f"**{concept.get('concept_name', 'Concept')}**")
                    if rate is not None:
                        color = "red" if rate >= 0.6 else ("orange" if rate >= 0.3 else "green")
                        st.badge(f"Error: {rate * 100:.0f}%", color=color)
                    else:
                        st.badge("Not tested yet", color="gray")

    with tab_queue:
        if combined_results:
            priority_labels = {
                1: "🔴 High Priority (Wrong + Sure)",
                2: "🟠 Medium Priority (Wrong + Unsure/Guess)",
                3: "🟡 Review Guess (Correct + Guess)",
                4: "🟢 Mastered (Correct + Sure)",
            }
            for item in sort_by_confidence_priority(combined_results):
                prio = confidence_priority(
                    bool(item.get("is_correct")),
                    item.get("confidence"),
                )
                label = priority_labels.get(prio, "Review")
                with st.expander(f"{label} — {item.get('question', '')[:80]}"):
                    st.write(f"**Your Answer:** {item.get('wrong_ans', '')}")
                    st.write(f"**Correct Answer:** {item.get('correct_ans', '')}")
                    st.write(f"**Confidence:** {item.get('confidence', 'N/A')}")
                    if item.get("margin_note"):
                        st.info(item["margin_note"])
        else:
            st.info("Complete some questions in Step 2 (Quiz) to see your prioritized review queue.")

    with tab_heatmap:
        pdf_path = st.session_state.pdf_path
        if pdf_path and Path(pdf_path).exists() and st.session_state.total_pages > 0:
            with st.container(horizontal=True, vertical_alignment="bottom"):
                selected_page = st.number_input(
                    "Page Number",
                    min_value=1,
                    max_value=int(st.session_state.total_pages),
                    value=1,
                    step=1,
                    key="heatmap_page_select",
                )
                gen_hm = st.button(
                    "Generate Page Heatmap",
                    type="primary",
                    width="content",
                    key="generate_heatmap_btn",
                )

            if gen_hm:
                combined_concept_rates: dict[int, float] = dict(error_rates)
                if is_db_connected() and st.session_state.doc_id:
                    try:
                        db_rates = db_manager.get_error_rates(
                            st.session_state.doc_id,
                            min_students=1,
                        )
                        for r in db_rates:
                            cid = int(r["concept_id"])
                            if cid not in combined_concept_rates:
                                combined_concept_rates[cid] = max(
                                    0.0, min(1.0, float(r["error_rate"]) / 100.0)
                                )
                    except Exception:
                        pass

                if not combined_concept_rates:
                    st.info(
                        "No quiz answers recorded yet — showing default low error rate (green). "
                        "Take a quiz first for an accurate error heatmap!"
                    )

                block_error_map: dict[int, float] = {}
                for concept in st.session_state.concepts:
                    cid = concept.get("concept_id")
                    rate = combined_concept_rates.get(cid, 0.0)
                    for b_idx in concept.get("block_indices", []):
                        block_error_map[int(b_idx)] = rate

                regions = [
                    {
                        "bbox": block["bbox"],
                        "error_rate": block_error_map.get(int(block["block_index"]), 0.0),
                    }
                    for block in st.session_state.blocks
                    if int(block.get("page_num", 0)) == int(selected_page)
                    and block.get("bbox")
                ]

                if not regions:
                    st.warning("No blocks found on this page to highlight.")
                else:
                    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
                    stem = Path(pdf_path).stem.replace(" ", "_")
                    out_img = OUTPUTS_DIR / f"{stem}_heatmap_p{int(selected_page)}.png"
                    try:
                        rendered_path = render_heatmap(
                            pdf_path, int(selected_page), regions, out_img
                        )
                        st.session_state.heatmap_paths[int(selected_page)] = rendered_path
                    except Exception as exc:
                        st.error(f"Heatmap Error: {exc}")

            cached_heatmap = st.session_state.heatmap_paths.get(int(selected_page))
            if cached_heatmap and Path(cached_heatmap).exists():
                st.caption("Legend: 🔴 High Error (≥60%) | 🟠 Needs Review (30–59%) | 🟢 Good (<30%)")
                st.image(
                    cached_heatmap,
                    caption=f"Error Heatmap — Page {int(selected_page)}",
                )
        else:
            st.warning("Original PDF file is not available for heatmap rendering.")

    if st.button(
        "Continue to Step 4: Revision Booklet →",
        type="primary",
        width="content",
        key="smart_to_booklet",
    ):
        st.session_state.page = "Revision Booklet"
        st.rerun()
