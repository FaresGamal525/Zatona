"""Step 3: Smart Review page with mastery status, prioritized mistakes, and PDF heatmap."""

from __future__ import annotations

import html
from pathlib import Path
import streamlit as st

import db_manager
from ai_engine import confidence_priority, sort_by_confidence_priority
from pdf_slicer import OUTPUTS_DIR, render_heatmap
from ui.services import compute_concept_error_rates, is_db_connected
from ui.state import all_quiz_results
from ui.styles import show_journey_stepper


CONCEPTS_PER_PAGE = 5
MASTERY_PER_PAGE = 5
BEFORE_AFTER_PER_PAGE = 6


def _paginate_slice(items: list, state_key: str, per_page: int) -> tuple[list, int, int, int, int]:
    """Return (page_items, current_page, total_pages, start_idx, end_idx) for a list."""
    total_items = len(items)
    total_pages = max(1, (total_items + per_page - 1) // per_page)
    current_page = max(0, min(int(st.session_state.get(state_key, 0)), total_pages - 1))
    st.session_state[state_key] = current_page
    start_idx = current_page * per_page
    end_idx = min(start_idx + per_page, total_items)
    return items[start_idx:end_idx], current_page, total_pages, start_idx, end_idx


def _render_pagination_controls(
    state_key: str,
    current_page: int,
    total_pages: int,
    total_items: int,
    start_idx: int,
    end_idx: int,
    noun: str = "concepts",
) -> None:
    """Render Previous / Page Numbers / Next pagination controls when multiple pages exist."""
    if total_pages <= 1:
        return

    st.caption(
        f"Showing {start_idx + 1}–{end_idx} of {total_items} {noun} "
        f"(Page {current_page + 1} of {total_pages})"
    )

    with st.container(
        horizontal=True,
        horizontal_alignment="distribute",
        vertical_alignment="center",
    ):
        if st.button(
            "← Previous",
            key=f"{state_key}_prev",
            disabled=(current_page == 0),
            width="content",
        ):
            st.session_state[state_key] = current_page - 1
            st.rerun()

        with st.container(horizontal=True, vertical_alignment="center", gap="small"):
            window_start = max(0, current_page - 2)
            window_end = min(total_pages, window_start + 5)
            window_start = max(0, window_end - 5)

            for page_idx in range(window_start, window_end):
                is_current = page_idx == current_page
                if st.button(
                    str(page_idx + 1),
                    type="primary" if is_current else "secondary",
                    key=f"{state_key}_p_{page_idx}",
                    width="content",
                ):
                    if not is_current:
                        st.session_state[state_key] = page_idx
                        st.rerun()

        if st.button(
            "Next →",
            key=f"{state_key}_next",
            disabled=(current_page >= total_pages - 1),
            width="content",
        ):
            st.session_state[state_key] = current_page + 1
            st.rerun()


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

    page_rows, current_page, total_pages, start_idx, end_idx = _paginate_slice(
        before_after, "smart_ba_page", BEFORE_AFTER_PER_PAGE
    )

    cards_html: list[str] = []
    for ba in page_rows:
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
    _render_pagination_controls(
        "smart_ba_page",
        current_page,
        total_pages,
        len(before_after),
        start_idx,
        end_idx,
    )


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
                    page_mastery, m_page, m_total_pages, m_start, m_end = _paginate_slice(
                        mastery_rows, "smart_mastery_page", MASTERY_PER_PAGE
                    )
                    for m in page_mastery:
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
                    _render_pagination_controls(
                        "smart_mastery_page",
                        m_page,
                        m_total_pages,
                        len(mastery_rows),
                        m_start,
                        m_end,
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
        concepts = st.session_state.concepts
        if not concepts:
            st.info("No concepts found for this lecture.")
        else:
            page_concepts, c_page, c_total_pages, c_start, c_end = _paginate_slice(
                concepts, "smart_concepts_page", CONCEPTS_PER_PAGE
            )
            for concept in page_concepts:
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

            _render_pagination_controls(
                "smart_concepts_page",
                c_page,
                c_total_pages,
                len(concepts),
                c_start,
                c_end,
            )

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
