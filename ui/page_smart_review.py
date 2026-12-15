"""Step 3: Smart Review page with mastery status, prioritized mistakes, and PDF heatmap."""

from __future__ import annotations

import html
from pathlib import Path
import streamlit as st

import db_manager
from ai_engine import confidence_priority, sort_by_confidence_priority
from pdf_slicer import OUTPUTS_DIR, render_heatmap
from ui.notifications import notify_error, notify_info, notify_success, notify_warning
from ui.services import compute_concept_error_rates, is_db_connected
from ui.state import all_quiz_results
from ui.styles import show_journey_stepper


def _render_before_after_section(before_after: list[dict]) -> None:
    """Render styled comparison cards and summary metrics for Before vs After Revision."""
    st.subheader("Before vs After Revision")

    before_vals = [float(b["before_score"]) for b in before_after if b.get("before_score") is not None]
    after_vals = [float(b["after_score"]) for b in before_after if b.get("after_score") is not None]
    imp_vals = [float(b["improvement"]) for b in before_after if b.get("improvement") is not None]

    avg_before = sum(before_vals) / len(before_vals) if before_vals else None
    avg_after = sum(after_vals) / len(after_vals) if after_vals else None
    avg_imp = sum(imp_vals) / len(imp_vals) if imp_vals else None

    with st.grid(3):
        st.metric(
            "Avg Before Revision",
            f"{avg_before:.1f}%" if avg_before is not None else "N/A",
            border=True,
        )
        st.metric(
            "Avg After Revision",
            f"{avg_after:.1f}%" if avg_after is not None else "N/A",
            delta=f"{avg_imp:+.1f}%" if avg_imp is not None else None,
            border=True,
        )
        st.metric(
            "Improved Concepts",
            f"{sum(1 for v in imp_vals if v > 0)} / {len(before_after)}",
            border=True,
        )

    cards_html: list[str] = []
    for ba in before_after:
        name = html.escape(str(ba.get("concept_name") or "Concept"))
        b_score = ba.get("before_score")
        a_score = ba.get("after_score")
        imp = ba.get("improvement")

        b_pct = max(0.0, min(100.0, float(b_score))) if b_score is not None else 0.0
        a_pct = max(0.0, min(100.0, float(a_score))) if a_score is not None else 0.0
        b_txt = f"{float(b_score):.1f}%" if b_score is not None else "N/A"
        a_txt = f"{float(a_score):.1f}%" if a_score is not None else "N/A"

        if imp is not None:
            imp_val = float(imp)
            if imp_val > 0:
                pill_cls = "ba-pill-up"
                pill_txt = f"▲ +{imp_val:.1f}%"
            elif imp_val < 0:
                pill_cls = "ba-pill-down"
                pill_txt = f"▼ {imp_val:.1f}%"
            else:
                pill_cls = "ba-pill-flat"
                pill_txt = "0.0%"
        elif b_score is not None and a_score is None:
            pill_cls = "ba-pill-pending"
            pill_txt = "Awaiting Post-Quiz"
        else:
            pill_cls = "ba-pill-pending"
            pill_txt = "Not Tested"

        if a_score is None:
            after_cls = "ba-fill-after-mid"
        elif a_pct >= 75.0:
            after_cls = "ba-fill-after-good"
        elif a_pct >= 50.0:
            after_cls = "ba-fill-after-mid"
        else:
            after_cls = "ba-fill-after-low"

        cards_html.append(
            f'<div class="ba-card">'
            f'  <div class="ba-card-top">'
            f'    <div class="ba-concept">{name}</div>'
            f'    <span class="ba-pill {pill_cls}">{pill_txt}</span>'
            f'  </div>'
            f'  <div class="ba-rows">'
            f'    <div class="ba-row">'
            f'      <span class="ba-label">Before</span>'
            f'      <div class="ba-track"><div class="ba-fill ba-fill-before" style="width:{b_pct:.1f}%"></div></div>'
            f'      <span class="ba-val">{b_txt}</span>'
            f'    </div>'
            f'    <div class="ba-row">'
            f'      <span class="ba-label">After</span>'
            f'      <div class="ba-track"><div class="ba-fill {after_cls}" style="width:{a_pct:.1f}%"></div></div>'
            f'      <span class="ba-val">{a_txt}</span>'
            f'    </div>'
            f'  </div>'
            f'</div>'
        )

    st.html(f'<div class="ba-grid">{"".join(cards_html)}</div>')


def render_smart_review_page() -> None:
    """Render Step 3: mastery metrics, prioritized mistakes queue, and PDF heatmap."""
    show_journey_stepper()
    st.html('<h1 class="fa-title"><i class="fa-solid fa-chart-line"></i> Step 3: Smart Review</h1>')
    st.caption("See your weak concepts, prioritized mistakes, and visual PDF error heatmap.")

    if not st.session_state.analysis_done:
        notify_warning("Please upload and analyze a lecture in Step 1 first.")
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
                    _render_before_after_section(before_after)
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
                        notify_info(item["margin_note"], title="AI Margin Note")
        else:
            notify_info("Complete some questions in Step 2 (Quiz) to see your prioritized review queue.")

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
                    notify_info(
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
                    notify_warning("No blocks found on this page to highlight.")
                else:
                    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
                    stem = Path(pdf_path).stem.replace(" ", "_")
                    out_img = OUTPUTS_DIR / f"{stem}_heatmap_p{int(selected_page)}.png"
                    try:
                        rendered_path = render_heatmap(
                            pdf_path, int(selected_page), regions, out_img
                        )
                        st.session_state.heatmap_paths[int(selected_page)] = rendered_path
                        notify_success(f"Heatmap ready for page {int(selected_page)}.", toast=True, inline=False)
                    except Exception as exc:
                        notify_error("Could not generate the page heatmap", exc=exc)

            cached_heatmap = st.session_state.heatmap_paths.get(int(selected_page))
            if cached_heatmap and Path(cached_heatmap).exists():
                st.caption("Legend: 🔴 High Error (≥60%) | 🟠 Needs Review (30–59%) | 🟢 Good (<30%)")
                st.image(
                    cached_heatmap,
                    caption=f"Error Heatmap — Page {int(selected_page)}",
                )
        else:
            notify_warning("Original PDF file is not available for heatmap rendering.")

    if st.button(
        "Continue to Step 4: Revision Booklet →",
        type="primary",
        width="content",
        key="smart_to_booklet",
    ):
        st.session_state.page = "Revision Booklet"
        st.rerun()
