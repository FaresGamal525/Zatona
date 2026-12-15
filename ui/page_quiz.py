"""Step 2: Adaptive Quiz page with 10-question pagination and confidence tracking."""

from __future__ import annotations

import streamlit as st

import db_manager
from ai_engine import generate_quiz
from ui.notifications import notify_error, notify_info, notify_success, notify_warning
from ui.services import evaluate_quiz_question, is_db_connected
from ui.state import get_concept_name
from ui.styles import show_journey_stepper


def _reset_quiz_state() -> None:
    """Clear current quiz questions and answers."""
    st.session_state.questions = []
    st.session_state.quiz_generated = False
    st.session_state.quiz_page = 0
    st.session_state.quiz_answers = {}
    st.session_state.quiz_results = {}


def render_quiz_page(use_mock: bool) -> None:
    """Render Step 2: generate, take, paginate, and evaluate quizzes."""
    show_journey_stepper()
    st.html('<h1 class="fa-title"><i class="fa-solid fa-circle-question"></i> Step 2: Adaptive Quiz</h1>')
    st.caption("Test your understanding, track your confidence, and get AI explanations.")

    if not st.session_state.analysis_done:
        notify_warning("Please upload and analyze a lecture in Step 1 first.")
        if st.button("← Go to Step 1: My Lectures", type="primary", key="quiz_go_step1"):
            st.session_state.page = "My Lectures"
            st.rerun()
        return

    if use_mock:
        notify_info("Demo Mode is ON — using sample questions for interface testing.", title="Demo Mode")

    if not st.session_state.quiz_generated:
        with st.container(border=True):
            st.markdown(f"**Lecture:** {st.session_state.lecture_name}")
            quiz_type = (
                st.segmented_control(
                    "Quiz Stage",
                    ["pre_revision", "post_revision"],
                    default="pre_revision",
                    format_func=lambda x: (
                        "Pre-Revision (Diagnostic)"
                        if x == "pre_revision"
                        else "Post-Revision (After Study)"
                    ),
                    key="quiz_type_select",
                )
                or "pre_revision"
            )

            if st.button("Generate Quiz", type="primary", width="content", key="gen_quiz_btn"):
                with st.spinner("Generating questions..."):
                    try:
                        questions = generate_quiz(
                            st.session_state.concepts,
                            per_concept=10,
                            use_mock=use_mock,
                        )

                        quiz_id = None
                        if (
                            is_db_connected()
                            and st.session_state.doc_id
                            and st.session_state.student_id
                        ):
                            try:
                                db_manager.save_questions(
                                    [{**q, "is_approved": True} for q in questions]
                                )
                                quiz_id = db_manager.create_quiz(
                                    st.session_state.student_id,
                                    st.session_state.doc_id,
                                    quiz_type,
                                )
                                db_questions = db_manager.get_quiz_questions(
                                    st.session_state.student_id,
                                    st.session_state.doc_id,
                                    quiz_type,
                                )
                                if db_questions:
                                    db_questions = sorted(
                                        db_questions,
                                        key=lambda dq: int(dq["question_id"]),
                                        reverse=True,
                                    )[: len(questions)]
                                    db_questions.reverse()
                                    questions = [
                                        {
                                            "question_id": int(dq["question_id"]),
                                            "concept_id": int(dq["concept_id"]),
                                            "question": dq["question_text"],
                                            "options": [o["option_text"] for o in (dq.get("options") or [])],
                                            "option_ids": [int(o["option_id"]) for o in (dq.get("options") or [])],
                                            "correct_index": next(
                                                (
                                                    i
                                                    for i, o in enumerate(dq.get("options") or [])
                                                    if o.get("is_correct")
                                                ),
                                                0,
                                            ),
                                        }
                                        for dq in db_questions
                                    ]
                            except Exception:
                                quiz_id = None

                        st.session_state.quiz_id = quiz_id
                        st.session_state.questions = questions
                        st.session_state.quiz_generated = True
                        st.session_state.quiz_page = 0
                        st.session_state.quiz_answers = {}
                        st.session_state.quiz_results = {}
                        notify_success("Quiz generated successfully!", toast=True, inline=False)
                        st.rerun()
                    except Exception as exc:
                        notify_error("Could not generate the quiz", exc=exc)
        return

    questions = st.session_state.questions
    total_questions = len(questions)

    # Group questions by concept so each page displays one concept's questions
    grouped_indices: dict[object, list[int]] = {}
    concept_order: list[object] = []
    for idx, q in enumerate(questions):
        cid = q.get("concept_id")
        if cid not in grouped_indices:
            grouped_indices[cid] = []
            concept_order.append(cid)
        grouped_indices[cid].append(idx)

    concept_pages: list[tuple[str, list[int]]] = [
        (get_concept_name(cid), grouped_indices[cid]) for cid in concept_order
    ] or [("Quiz", [])]

    total_quiz_pages = len(concept_pages)
    current_page = max(0, min(int(st.session_state.quiz_page), total_quiz_pages - 1))
    st.session_state.quiz_page = current_page

    current_concept_name, page_indices = concept_pages[current_page]

    answered_count = sum(
        1
        for k in st.session_state.quiz_results
        if isinstance(k, int) and 0 <= k < total_questions
    )
    correct_count = sum(
        1
        for k, v in st.session_state.quiz_results.items()
        if isinstance(k, int) and 0 <= k < total_questions and v.get("is_correct")
    )

    with st.grid(4):
        st.metric("Questions", total_questions, border=True)
        st.metric("Concept", f"{current_page + 1} / {total_quiz_pages}", border=True)
        st.metric("Answered", f"{answered_count} / {total_questions}", border=True)
        st.metric(
            "Score",
            f"{correct_count} / {answered_count}" if answered_count else "0 / 0",
            border=True,
        )

    if total_questions > 0:
        st.progress(min(1.0, answered_count / total_questions))

    st.subheader(f"Concept {current_page + 1} of {total_quiz_pages}: {current_concept_name}")
    st.caption(f"Showing {len(page_indices)} questions for this concept")

    for pos_in_concept, index in enumerate(page_indices, start=1):
        question = questions[index]
        saved_result = st.session_state.quiz_results.get(index)
        saved_choice = st.session_state.quiz_answers.get(index, {})
        concept_label = get_concept_name(question.get("concept_id"))

        with st.container(border=True):
            with st.container(
                horizontal=True,
                horizontal_alignment="distribute",
                vertical_alignment="center",
            ):
                status_badge = ""
                if saved_result:
                    status_badge = " ✅" if saved_result["is_correct"] else " ❌"
                st.markdown(f"**Question {index + 1} of {total_questions}{status_badge}**")
                st.badge(concept_label[:26], color="blue")

            st.markdown(f"##### {question['question']}")

            options = question["options"]
            prev_opt_idx = saved_choice.get("option_index")
            if prev_opt_idx is not None and not (0 <= prev_opt_idx < len(options)):
                prev_opt_idx = None

            selected_answer = st.radio(
                f"Question {index + 1} options",
                options,
                key=f"quiz_question_{index}",
                index=prev_opt_idx,
                label_visibility="collapsed",
            )

            conf_options = ["sure", "unsure", "guess"]
            prev_conf = saved_choice.get("confidence", "sure")
            if prev_conf not in conf_options:
                prev_conf = "sure"

            with st.container(
                horizontal=True,
                horizontal_alignment="distribute",
                vertical_alignment="bottom",
            ):
                confidence = (
                    st.segmented_control(
                        "Confidence",
                        conf_options,
                        default=prev_conf,
                        format_func=lambda c: {
                            "sure": "Sure",
                            "unsure": "Unsure",
                            "guess": "Guess",
                        }[c],
                        key=f"quiz_confidence_{index}",
                    )
                    or "sure"
                )

                if selected_answer is not None:
                    st.session_state.quiz_answers[index] = {
                        "option_index": options.index(selected_answer),
                        "confidence": confidence,
                    }

                if st.button(
                    "Checked ✓" if saved_result else "Check Answer",
                    type="secondary" if saved_result else "primary",
                    width="content",
                    key=f"check_answer_{index}",
                ):
                    if selected_answer is None:
                        notify_warning("Please select an answer first.")
                    else:
                        evaluate_quiz_question(
                            index, question, selected_answer, confidence, use_mock
                        )
                        st.rerun()

            if saved_result:
                if saved_result["is_correct"]:
                    notify_success("Correct answer!")
                else:
                    notify_error(
                        f"Incorrect. Correct answer: **{saved_result['correct_ans']}**",
                        title="Incorrect Answer",
                    )
                if saved_result.get("margin_note"):
                    notify_info(saved_result["margin_note"], title="AI Margin Note")

    with st.container(
        horizontal=True,
        horizontal_alignment="distribute",
        vertical_alignment="center",
    ):
        if st.button(
            "← Back to Questions",
            key="quiz_prev_page",
            disabled=(current_page == 0),
            width="content",
        ):
            st.session_state.quiz_page = current_page - 1
            st.rerun()

        if st.button(
            "Check All on Page",
            type="primary",
            key="quiz_check_page",
            width="content",
        ):
            checked_any = False
            with st.spinner("Checking your answers..."):
                for idx in page_indices:
                    if idx in st.session_state.quiz_results:
                        continue
                    choice = st.session_state.quiz_answers.get(idx)
                    if choice and choice.get("option_index") is not None:
                        q_obj = questions[idx]
                        opt_idx = int(choice["option_index"])
                        if 0 <= opt_idx < len(q_obj["options"]):
                            evaluate_quiz_question(
                                idx,
                                q_obj,
                                q_obj["options"][opt_idx],
                                choice.get("confidence", "sure"),
                                use_mock,
                            )
                            checked_any = True
            if checked_any:
                notify_success("Page answers checked!", toast=True, inline=False)
                st.rerun()
            else:
                notify_warning("Select answers for unanswered questions on this page first.")

        if st.button(
            "Next →",
            key="quiz_next_page",
            disabled=(current_page >= total_quiz_pages - 1),
            width="content",
        ):
            st.session_state.quiz_page = current_page + 1
            st.rerun()

    if answered_count > 0:
        with st.container(border=True):
            st.markdown(
                f"**Progress:** {answered_count}/{total_questions} answered — Score: **{correct_count}/{answered_count}**"
            )
            with st.container(
                horizontal=True,
                horizontal_alignment="distribute",
                vertical_alignment="center",
            ):
                if st.button(
                    "Continue to Step 3: Smart Review →",
                    type="primary",
                    width="content",
                    key="quiz_to_smart",
                ):
                    st.session_state.page = "Smart Learning"
                    st.rerun()
                if st.button("Generate New Quiz", width="content", key="quiz_reset_btn"):
                    _reset_quiz_state()
                    st.rerun()
    else:
        if st.button("Generate New Quiz", key="quiz_reset_btn_empty"):
            _reset_quiz_state()
            st.rerun()
