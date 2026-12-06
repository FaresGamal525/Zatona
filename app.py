import os
import streamlit as st
from pathlib import Path
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent / ".env")

from pdf_slicer import (
    CROPS_DIR,
    OUTPUTS_DIR,
    UPLOADS_DIR,
    crop_block_to_image,
    extract_blocks,
    render_heatmap,
)
from ai_engine import (
    classify_blocks_into_concepts,
    confidence_priority,
    generate_margin_note,
    generate_quiz,
    sort_by_confidence_priority,
)
import db_manager


# ================= PAGE CONFIG =================

st.set_page_config(
    page_title="Zatona | AI Learning",
    page_icon="📚",
    layout="wide"
)


# ================= SESSION STATE =================

defaults = {
    "page": "Home",
    "student_id": None,
    "doc_id": None,
    "quiz_id": None,
    "lecture_name": None,
    "pdf_path": None,
    "total_pages": 0,
    "blocks": [],
    "concepts": [],
    "concept_crops": {},
    "questions": [],
    "quiz_generated": False,
    "quiz_page": 0,
    "quiz_answers": {},
    "quiz_results": {},
    "compiled_pdf_path": None,
    "heatmap_paths": {},
    "analysis_done": False,
}

for key, value in defaults.items():
    if key not in st.session_state:
        st.session_state[key] = value


# ================= HELPER FUNCTIONS =================

def _is_db_connected() -> bool:
    """Return True if PostgreSQL is reachable via db_manager."""

    try:
        with db_manager.get_connection():
            return True
    except Exception:
        return False


def _load_document_from_db(doc: dict) -> None:
    """Load a previously saved document and its concepts/blocks from PostgreSQL."""

    doc_id = int(doc["doc_id"])
    db_concepts = db_manager.get_concepts(doc_id)

    all_blocks: list[dict] = []
    formatted_concepts: list[dict] = []
    for c in db_concepts:
        c_blocks = c.get("blocks") or []
        all_blocks.extend(c_blocks)
        formatted_concepts.append(
            {
                "concept_id": int(c["concept_id"]),
                "concept_name": c["concept_name"],
                "summary": "",
                "block_indices": [int(b["block_index"]) for b in c_blocks],
                "context_text": "\n".join(b.get("text", "") for b in c_blocks),
                "pages": sorted({int(b.get("page_num", 1)) for b in c_blocks}),
                "related_blocks": c_blocks,
            }
        )

    st.session_state.doc_id = doc_id
    st.session_state.quiz_id = None
    st.session_state.lecture_name = doc.get("title") or Path(doc.get("file_path", "Lecture")).name
    st.session_state.pdf_path = doc.get("file_path")
    st.session_state.total_pages = int(doc.get("total_pages") or 0)
    st.session_state.blocks = all_blocks
    st.session_state.concepts = formatted_concepts
    st.session_state.concept_crops = {}
    st.session_state.questions = []
    st.session_state.quiz_generated = False
    st.session_state.quiz_page = 0
    st.session_state.quiz_answers = {}
    st.session_state.quiz_results = {}
    st.session_state.compiled_pdf_path = None
    st.session_state.heatmap_paths = {}
    st.session_state.analysis_done = True

    student_id = st.session_state.student_id
    if student_id:
        try:
            with db_manager.get_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        SELECT
                            q.concept_id,
                            q.question_text,
                            q.correct_answer,
                            qo.option_text,
                            qa.is_correct,
                            qa.confidence,
                            qa.margin_note
                        FROM quiz_answers qa
                        JOIN quizzes qz ON qz.quiz_id = qa.quiz_id
                        JOIN questions q ON q.question_id = qa.question_id
                        LEFT JOIN question_options qo ON qo.option_id = qa.selected_option_id
                        WHERE qz.student_id = %s AND qz.doc_id = %s
                        ORDER BY qa.answered_at DESC, qa.answer_id DESC
                        """,
                        (student_id, doc_id),
                    )
                    for idx, row in enumerate(cur.fetchall()):
                        cid, q_text, corr_ans, sel_ans, is_corr, conf, m_note = row
                        st.session_state.quiz_results[f"db_{idx}"] = {
                            "concept_id": int(cid),
                            "is_correct": bool(is_corr),
                            "confidence": conf,
                            "priority": confidence_priority(bool(is_corr), conf),
                            "question": q_text or "",
                            "wrong_ans": sel_ans or "",
                            "correct_ans": corr_ans or "",
                            "margin_note": m_note,
                        }
        except Exception:
            pass


def reset_lecture():
    """Clear the previous lecture data."""

    st.session_state.doc_id = None
    st.session_state.quiz_id = None
    st.session_state.lecture_name = None
    st.session_state.pdf_path = None
    st.session_state.total_pages = 0
    st.session_state.blocks = []
    st.session_state.concepts = []
    st.session_state.concept_crops = {}
    st.session_state.questions = []
    st.session_state.quiz_generated = False
    st.session_state.quiz_page = 0
    st.session_state.quiz_answers = {}
    st.session_state.quiz_results = {}
    st.session_state.compiled_pdf_path = None
    st.session_state.heatmap_paths = {}
    st.session_state.analysis_done = False


def _save_uploaded_pdf(uploaded_file) -> Path:
    """Persist the uploaded PDF in storage/uploads for slicing and heatmaps."""

    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    safe_name = Path(uploaded_file.name).name
    dest_path = UPLOADS_DIR / safe_name
    dest_path.write_bytes(uploaded_file.getvalue())
    return dest_path


def analyze_lecture(uploaded_file, use_mock=True):
    """
    Save the uploaded PDF, extract its blocks,
    and classify them into concepts.
    """

    saved_path = _save_uploaded_pdf(uploaded_file)

    # Call Omar's PDF extraction function.
    total_pages, blocks = extract_blocks(saved_path)

    if not blocks:
        raise ValueError(
            "No content could be extracted from this PDF."
        )

    # Keep meaningful text blocks for AI classification.
    text_blocks = []

    ignored_labels = {
        "[image]",
        "[drawing]",
        "[table]",
        "[picture]",
    }

    for block in blocks:

        text = str(block.get("text", "")).strip()

        if not text:
            continue

        if text.lower() in ignored_labels:
            continue

        text_blocks.append(block)

    if not text_blocks:
        raise ValueError(
            "No readable text was found. "
            "The PDF may contain scanned images only."
        )

    # Call Abdelsalam's AI classification function.
    concepts = classify_blocks_into_concepts(
        text_blocks,
        use_mock=use_mock
    )

    # Build a map to connect block indexes with their text.
    blocks_map = {
        int(block["block_index"]): block
        for block in text_blocks
    }

    # Add extra information to every concept.
    for index, concept in enumerate(concepts, start=1):

        concept["concept_id"] = index

        related_blocks = []

        for block_index in concept.get("block_indices", []):

            block = blocks_map.get(int(block_index))

            if block:
                related_blocks.append(block)

        concept["context_text"] = "\n".join(
            block.get("text", "")
            for block in related_blocks
        )

        concept["pages"] = sorted({
            block.get("page_num", 1)
            for block in related_blocks
        })
        concept["related_blocks"] = related_blocks

    doc_id = None
    if _is_db_connected():
        try:
            doc_id = db_manager.save_document_structure(
                title=uploaded_file.name,
                file_path=str(saved_path),
                total_pages=total_pages,
                concepts_with_blocks=[
                    {
                        "concept_name": c.get("concept_name", f"Concept {i}"),
                        "is_approved": True,
                        "blocks": c.get("related_blocks") or [],
                    }
                    for i, c in enumerate(concepts, start=1)
                ],
                student_id=st.session_state.student_id,
            )
            saved_concepts = db_manager.get_concepts(doc_id)
            for local_c, db_c in zip(concepts, saved_concepts):
                local_c["concept_id"] = int(db_c["concept_id"])
        except Exception:
            doc_id = None

    # Save results in Streamlit session state.
    st.session_state.doc_id = doc_id
    st.session_state.quiz_id = None
    st.session_state.lecture_name = uploaded_file.name
    st.session_state.pdf_path = str(saved_path)
    st.session_state.total_pages = total_pages
    st.session_state.blocks = blocks
    st.session_state.concepts = concepts
    st.session_state.concept_crops = {}
    st.session_state.questions = []
    st.session_state.quiz_generated = False
    st.session_state.quiz_page = 0
    st.session_state.quiz_answers = {}
    st.session_state.quiz_results = {}
    st.session_state.compiled_pdf_path = None
    st.session_state.heatmap_paths = {}
    st.session_state.analysis_done = True

    return True


def show_concepts():

    concepts = st.session_state.concepts

    if not concepts:
        st.warning("No concepts found.")
        return

    st.subheader("Extracted Concepts")

    for concept in concepts:

        pages = concept.get("pages", [])

        page_text = ", ".join(
            str(page) for page in pages
        ) if pages else "Unknown"

        with st.expander(
            f"📘 {concept.get('concept_name', 'Concept')} "
            f"| Page(s): {page_text}"
        ):

            st.write(
                concept.get(
                    "summary",
                    "No summary available."
                )
            )

            st.markdown("**Lecture Content:**")

            st.write(
                concept.get(
                    "context_text",
                    "No source text available."
                )
            )

            concept_id = concept.get("concept_id")
            crop_path = st.session_state.concept_crops.get(concept_id)
            if crop_path and Path(crop_path).exists():
                st.image(crop_path, caption=f"PDF Snippet - {concept.get('concept_name', 'Concept')}")


def _crop_concept_snippet(concept: dict) -> str | None:
    """Crop the first representative PDF block for a concept and cache its path."""

    concept_id = concept.get("concept_id")
    cached = st.session_state.concept_crops.get(concept_id)
    if cached and Path(cached).exists():
        return cached

    pdf_path = st.session_state.pdf_path
    related_blocks = concept.get("related_blocks") or []
    if not pdf_path or not Path(pdf_path).exists() or not related_blocks:
        return None

    first_block = related_blocks[0]
    page_num = int(first_block.get("page_num", 1))
    bbox = first_block.get("bbox")
    if not bbox:
        return None

    CROPS_DIR.mkdir(parents=True, exist_ok=True)
    stem = Path(pdf_path).stem.replace(" ", "_")
    out_path = CROPS_DIR / f"{stem}_concept_{concept_id}_p{page_num}.png"
    crop_str = crop_block_to_image(pdf_path, page_num, bbox, out_path)
    st.session_state.concept_crops[concept_id] = crop_str
    return crop_str


def _get_concept_context(concept_id) -> str:
    """Return source context_text for a given concept_id."""

    for concept in st.session_state.concepts:
        if concept.get("concept_id") == concept_id:
            return concept.get("context_text", "")
    return ""


def _compute_concept_error_rates() -> dict[int, float]:
    """Compute per-concept error rate (0.0 to 1.0) from recorded quiz answers."""

    stats: dict[int, list[bool]] = {}
    for result in st.session_state.quiz_results.values():
        cid = result.get("concept_id")
        if cid is not None:
            stats.setdefault(int(cid), []).append(bool(result.get("is_correct")))

    rates: dict[int, float] = {}
    for cid, outcomes in stats.items():
        wrong_count = sum(1 for ok in outcomes if not ok)
        rates[cid] = wrong_count / len(outcomes) if outcomes else 0.0
    return rates


def _build_study_guide_data(
    title: str,
    subtitle: str,
    course_name: str,
    include_crops: bool = True,
    include_margin_notes: bool = True,
) -> dict:
    """Build the dictionary expected by pdf_compiler.compile_study_guide_pdf."""

    prioritized_results = sort_by_confidence_priority(
        list(st.session_state.quiz_results.values())
    )
    top_result_by_concept: dict[int, dict] = {}
    for res in prioritized_results:
        cid = res.get("concept_id")
        if cid is not None and int(cid) not in top_result_by_concept:
            top_result_by_concept[int(cid)] = res

    db_notes_by_concept: dict[int, str] = {}
    if (
        _is_db_connected()
        and st.session_state.student_id
        and st.session_state.doc_id
    ):
        try:
            rev_data = db_manager.get_revision_data(
                st.session_state.student_id,
                st.session_state.doc_id,
            )
            for sec in rev_data.get("sections", []):
                w_cid = sec.get("concept_id")
                for wa in sec.get("margin_notes", []):
                    if w_cid is not None and wa.get("margin_note") and int(w_cid) not in db_notes_by_concept:
                        db_notes_by_concept[int(w_cid)] = wa["margin_note"]
        except Exception:
            pass

    items_with_priority = []
    for concept in st.session_state.concepts:
        cid = concept.get("concept_id")
        pages = concept.get("pages") or []
        page_number = pages[0] if pages else None

        context_lines = [
            line.strip()
            for line in (concept.get("context_text") or "").splitlines()
            if line.strip()
        ]
        bullets = context_lines[:4]

        image_uri = None
        if include_crops:
            crop_path = _crop_concept_snippet(concept)
            if crop_path and Path(crop_path).exists():
                image_uri = Path(crop_path).resolve().as_uri()

        margin_note = None
        top_res = top_result_by_concept.get(int(cid)) if cid is not None else None
        if include_margin_notes:
            if top_res and (not top_res.get("is_correct") or top_res.get("confidence") == "guess"):
                margin_note = top_res.get("margin_note") or generate_margin_note(
                    top_res.get("question", ""),
                    top_res.get("wrong_ans", ""),
                    top_res.get("correct_ans", ""),
                    concept.get("context_text", ""),
                )
            elif cid is not None and int(cid) in db_notes_by_concept:
                margin_note = db_notes_by_concept[int(cid)]

        prio = (
            confidence_priority(
                bool(top_res.get("is_correct")),
                top_res.get("confidence"),
            )
            if top_res
            else 4
        )
        items_with_priority.append(
            (
                prio,
                {
                    "heading": concept.get("concept_name", f"مفهوم {cid}"),
                    "page_number": page_number,
                    "summary": concept.get("summary", ""),
                    "bullets": bullets,
                    "image_path": image_uri,
                    "margin_note": margin_note,
                },
            )
        )

    items = [item for _, item in sorted(items_with_priority, key=lambda pair: pair[0])]

    return {
        "title": title,
        "subtitle": subtitle,
        "course_name": course_name,
        "sections": [
            {
                "title": "المفاهيم الأساسية والمراجعة",
                "items": items,
            }
        ],
    }


def show_back_button():

    if st.button("Back to Home", key="back_home"):

        st.session_state.page = "Home"
        st.rerun()


# ================= DESIGN =================

st.markdown("""
<style>

.stApp {
    background-color: #F5F7FC;
}

.block-container {
    padding: 2rem 3rem;
}

[data-testid="stSidebar"] {
    background-color: #142D4E;
}

/* Sidebar text */
[data-testid="stSidebar"] p,
[data-testid="stSidebar"] label,
[data-testid="stSidebar"] h1,
[data-testid="stSidebar"] h2,
[data-testid="stSidebar"] h3,
[data-testid="stSidebar"] span {
    color: #FFFFFF !important;
}

/* Sidebar input fields */
[data-testid="stSidebar"] input,
[data-testid="stSidebar"] textarea {
    background-color: #FFFFFF !important;
    color: #142D4E !important;
}

/* Sidebar dropdown */
[data-testid="stSidebar"] [data-baseweb="select"] * {
    color: #142D4E !important;
}
    
}

.hero {
    background: linear-gradient(120deg, #173B67, #2878D0);
    padding: 40px;
    border-radius: 20px;
    margin-bottom: 30px;
}

.hero h1 {
    color: white;
    font-size: 36px;
    font-weight: 800;
}

.hero p {
    color: #E3EDFF;
    font-size: 17px;
}

.metric-card {
    background-color: white;
    padding: 25px;
    border-radius: 18px;
    border: 1px solid #E2E8F0;
    min-height: 160px;
}

.stButton button {
    background-color: #246BCE;
    color: white;
    border: none;
    border-radius: 12px;
    min-height: 45px;
    font-weight: 600;
    width: 100%;
}

.stButton button:hover {
    background-color: #174E9E;
    color: white;
}
/* Fix sidebar alert text visibility */
[data-testid="stSidebar"] [data-testid="stAlert"],
[data-testid="stSidebar"] [data-testid="stAlert"] * {
    color: #142D4E !important;
}

/* Fix sidebar dropdown */
[data-testid="stSidebar"] [data-baseweb="select"] * {
    color: #142D4E !important;
}
</style>
""", unsafe_allow_html=True)


# ================= SIDEBAR =================

with st.sidebar:

    st.markdown("# 📚 Zatona")

    st.caption("AI Learning Assistant")

    st.divider()

    if st.button("Home", use_container_width=True):
        st.session_state.page = "Home"
        st.rerun()

    if st.button("My Lectures", use_container_width=True):
        st.session_state.page = "My Lectures"
        st.rerun()

    if st.button("Quizzes", use_container_width=True):
        st.session_state.page = "Quizzes"
        st.rerun()

    if st.button("Revision Booklet", use_container_width=True):
        st.session_state.page = "Revision Booklet"
        st.rerun()

    if st.button("Smart Learning", use_container_width=True):
        st.session_state.page = "Smart Learning"
        st.rerun()

    st.divider()

    st.caption("AI Settings")

    has_ai_key = any(
        os.getenv(k)
        for k in (
            "GEMINI_API_KEY",
            "GEMINI_API_KEYS",
            "OPENAI_API_KEY",
            "DEEPSEEK_API_KEY",
            "XAI_API_KEY",
        )
    )

    use_mock = st.checkbox(
        "Use Mock Mode",
        value=not has_ai_key,
        help=(
            "Mock Mode uses sample AI results without requiring "
            "an API key. Turn it off to use real AI."
        )
    )

    if use_mock:
        st.info("Demo Mode is ON")
    else:
        active_chain = os.getenv("AI_PROVIDER_CHAIN", "gemini")
        active_model = os.getenv("OPENAI_MODEL") or os.getenv("GEMINI_MODEL", "default")
        st.info(f"AI Mode is ON ({active_chain}: {active_model})")

    st.divider()
    st.caption("Database (PostgreSQL)")

    db_connected = _is_db_connected()
    if db_connected:
        st.success("PostgreSQL Connected")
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
            st.warning("No students found. Initialize DB below.")
    else:
        st.warning("DB Offline (Session Mode)")

    if st.button("Initialize DB (database.sql)", key="init_db_btn", use_container_width=True):
        try:
            db_manager.init_db()
            st.success("Database initialized from database.sql!")
            st.rerun()
        except Exception as exc:
            st.error(f"DB Init Error: {exc}")


# ================= HOME PAGE =================

if st.session_state.page == "Home":

    st.markdown("""
    <div class="hero">
        <h1>Welcome to Zatona!</h1>
        <p>Learn smarter. Understand better. Improve faster.</p>
    </div>
    """, unsafe_allow_html=True)

    st.subheader("Your Learning Dashboard")

    col1, col2, col3 = st.columns(3)

    with col1:

        st.markdown("""
        <div class="metric-card">
            <h2>My Lectures</h2>
            <p>Upload and analyze your lectures.</p>
        </div>
        """, unsafe_allow_html=True)

        if st.button("Open My Lectures"):
            st.session_state.page = "My Lectures"
            st.rerun()

    with col2:

        st.markdown("""
        <div class="metric-card">
            <h2>AI Analysis</h2>
            <p>Extract important concepts.</p>
        </div>
        """, unsafe_allow_html=True)

        if st.button("Open Quizzes"):
            st.session_state.page = "Quizzes"
            st.rerun()

    with col3:

        st.markdown("""
        <div class="metric-card">
            <h2>Smart Learning</h2>
            <p>Focus on what you need to improve.</p>
        </div>
        """, unsafe_allow_html=True)

        if st.button("Open Smart Learning"):
            st.session_state.page = "Smart Learning"
            st.rerun()

    st.divider()

    st.subheader("Upload Your Lecture")

    st.write("Choose your lecture PDF.")

    uploaded_file = st.file_uploader(
        "Choose your PDF file",
        type=["pdf"],
        key="home_upload"
    )

    if uploaded_file:

        st.success(f"Uploaded: {uploaded_file.name}")

        if st.button("Analyze Lecture", key="home_analyze"):

            with st.spinner(
                "Extracting PDF content and analyzing concepts..."
            ):

                try:

                    success = analyze_lecture(
                        uploaded_file,
                        use_mock=use_mock
                    )

                    if success:
                        st.success(
                            "Your lecture was analyzed successfully!"
                        )

                except Exception as e:

                    st.error(f"Analysis Error: {e}")

    # Show saved analysis.
    if st.session_state.analysis_done:

        st.divider()

        st.success(
            f"Current Lecture: {st.session_state.lecture_name}"
        )

        col1, col2 = st.columns(2)

        with col1:
            st.metric(
                "Total Pages",
                st.session_state.total_pages
            )

        with col2:
            st.metric(
                "Extracted Concepts",
                len(st.session_state.concepts)
            )

        show_concepts()


# ================= MY LECTURES =================

elif st.session_state.page == "My Lectures":

    st.title("My Lectures")

    st.write("Upload and manage your lecture files.")

    if _is_db_connected():
        try:
            saved_docs = db_manager.get_documents()
        except Exception:
            saved_docs = []

        if saved_docs:
            st.subheader("Saved Lectures in Database")
            doc_options = {
                f"#{d['doc_id']} — {d['title']} ({d['total_pages']} pages)": d
                for d in saved_docs
            }
            selected_doc_label = st.selectbox(
                "Choose a saved lecture to load:",
                list(doc_options.keys()),
                key="saved_doc_select",
            )
            if st.button("Load Selected Lecture", key="load_saved_doc_btn"):
                _load_document_from_db(doc_options[selected_doc_label])
                st.success("Lecture loaded from PostgreSQL!")
                st.rerun()
            st.divider()

    uploaded_file = st.file_uploader(
        "Upload a lecture PDF",
        type=["pdf"],
        key="lectures_upload"
    )

    if uploaded_file:

        st.success(f"Uploaded: {uploaded_file.name}")

        if st.button(
            "Analyze This Lecture",
            key="lectures_analyze"
        ):

            with st.spinner("Analyzing your lecture..."):

                try:

                    success = analyze_lecture(
                        uploaded_file,
                        use_mock=use_mock
                    )

                    if success:
                        st.success(
                            "Lecture processed successfully!"
                        )

                except Exception as e:

                    st.error(f"Analysis Error: {e}")

    if st.session_state.analysis_done:

        st.divider()

        st.subheader("Current Lecture")

        st.write(
            f"**File:** {st.session_state.lecture_name}"
        )

        st.write(
            f"**Pages:** {st.session_state.total_pages}"
        )

        st.write(
            f"**Concepts:** {len(st.session_state.concepts)}"
        )

        show_concepts()

        if st.button("Clear Current Lecture"):

            reset_lecture()
            st.rerun()

    show_back_button()


# ================= QUIZZES =================

elif st.session_state.page == "Quizzes":

    st.title("Quizzes")

    st.write("Test your understanding of your lectures.")

    if not st.session_state.analysis_done:

        st.warning(
            "Please upload and analyze a lecture first."
        )

    else:

        st.success(
            f"Lecture: {st.session_state.lecture_name}"
        )

        if use_mock:

            st.warning(
                "Mock Mode is ON. These are sample questions "
                "for testing the interface, not questions "
                "based on your actual lecture content."
            )

        if not st.session_state.quiz_generated:

            st.write(
                "Generate multiple-choice questions "
                "from your extracted concepts."
            )

            quiz_type = st.selectbox(
                "Quiz Stage",
                ["pre_revision", "post_revision"],
                format_func=lambda x: "Pre-Revision (Diagnostic)" if x == "pre_revision" else "Post-Revision (After Study)",
                key="quiz_type_select",
            )

            if st.button("Generate Quiz"):

                with st.spinner("Generating questions..."):

                    try:

                        questions = generate_quiz(
                            st.session_state.concepts,
                            per_concept=5,
                            use_mock=use_mock
                        )

                        quiz_id = None
                        if (
                            _is_db_connected()
                            and st.session_state.doc_id
                            and st.session_state.student_id
                        ):
                            try:
                                db_payload = [
                                    {**q, "is_approved": True}
                                    for q in questions
                                ]
                                db_manager.save_questions(db_payload)
                                quiz_id = db_manager.create_quiz(
                                    st.session_state.student_id,
                                    st.session_state.doc_id,
                                    quiz_type,
                                )
                                db_questions = db_manager.get_quiz_questions(
                                    st.session_state.student_id,
                                    st.session_state.doc_id,
                                    quiz_type,
                                    limit=len(questions),
                                )
                                if db_questions:
                                    normalized = []
                                    for dq in db_questions:
                                        opts = dq.get("options") or []
                                        opt_texts = [o["option_text"] for o in opts]
                                        opt_ids = [int(o["option_id"]) for o in opts]
                                        corr_idx = next(
                                            (i for i, o in enumerate(opts) if o.get("is_correct")),
                                            0,
                                        )
                                        normalized.append(
                                            {
                                                "question_id": int(dq["question_id"]),
                                                "concept_id": int(dq["concept_id"]),
                                                "question": dq["question_text"],
                                                "options": opt_texts,
                                                "option_ids": opt_ids,
                                                "correct_index": corr_idx,
                                            }
                                        )
                                    questions = normalized
                            except Exception:
                                quiz_id = None

                        st.session_state.quiz_id = quiz_id
                        st.session_state.questions = questions
                        st.session_state.quiz_generated = True
                        st.session_state.quiz_page = 0
                        st.session_state.quiz_answers = {}

                        st.success("Quiz generated successfully!")

                        st.rerun()

                    except Exception as e:

                        st.error(f"Quiz Generation Error: {e}")

        else:

            questions = st.session_state.questions
            questions_per_page = 10
            total_questions = len(questions)
            total_quiz_pages = max(1, (total_questions + questions_per_page - 1) // questions_per_page)

            current_page = max(0, min(int(st.session_state.quiz_page), total_quiz_pages - 1))
            st.session_state.quiz_page = current_page

            start_idx = current_page * questions_per_page
            end_idx = min(start_idx + questions_per_page, total_questions)

            st.subheader("Your Quiz")

            answered_count = len(st.session_state.quiz_results)
            col_meta1, col_meta2, col_meta3 = st.columns(3)
            with col_meta1:
                st.metric("Total Questions", total_questions)
            with col_meta2:
                st.metric("Page", f"{current_page + 1} / {total_quiz_pages}")
            with col_meta3:
                st.metric("Answered", f"{answered_count} / {total_questions}")

            if total_questions > 0:
                st.progress(answered_count / total_questions)

            st.caption(
                f"Showing questions {start_idx + 1}–{end_idx} of {total_questions}"
            )

            for index in range(start_idx, end_idx):
                question = questions[index]
                saved_result = st.session_state.quiz_results.get(index)
                saved_choice = st.session_state.quiz_answers.get(index, {})

                with st.container(border=True):
                    status_badge = ""
                    if saved_result:
                        status_badge = " ✅" if saved_result["is_correct"] else " ❌"

                    st.markdown(f"#### Question {index + 1}{status_badge}")
                    st.write(question["question"])

                    options = question["options"]
                    prev_opt_idx = saved_choice.get("option_index")
                    if prev_opt_idx is not None and not (0 <= prev_opt_idx < len(options)):
                        prev_opt_idx = None

                    selected_answer = st.radio(
                        "Choose your answer:",
                        options,
                        key=f"quiz_question_{index}",
                        index=prev_opt_idx,
                    )

                    conf_options = ["sure", "unsure", "guess"]
                    prev_conf = saved_choice.get("confidence", "sure")
                    prev_conf_idx = conf_options.index(prev_conf) if prev_conf in conf_options else 0

                    confidence = st.radio(
                        "How confident are you?",
                        conf_options,
                        horizontal=True,
                        key=f"quiz_confidence_{index}",
                        index=prev_conf_idx,
                    )

                    if selected_answer is not None:
                        st.session_state.quiz_answers[index] = {
                            "option_index": options.index(selected_answer),
                            "confidence": confidence,
                        }

                    if st.button(
                        "Check Answer",
                        key=f"check_answer_{index}"
                    ):

                        if selected_answer is None:

                            st.warning(
                                "Please select an answer first."
                            )

                        else:

                            selected_index = options.index(
                                selected_answer
                            )

                            correct_index = question["correct_index"]
                            is_correct = selected_index == correct_index
                            cid = question.get("concept_id")

                            margin_note = None
                            if not is_correct or confidence == "guess":
                                margin_note = generate_margin_note(
                                    question.get("question", ""),
                                    selected_answer,
                                    options[correct_index],
                                    _get_concept_context(cid),
                                )

                            if (
                                st.session_state.quiz_id
                                and question.get("question_id")
                                and question.get("option_ids")
                            ):
                                try:
                                    ans_res = db_manager.submit_answer(
                                        st.session_state.quiz_id,
                                        int(question["question_id"]),
                                        int(question["option_ids"][selected_index]),
                                        confidence,
                                    )
                                    if margin_note:
                                        db_manager.set_margin_note(
                                            int(ans_res["answer_id"]),
                                            margin_note,
                                        )
                                except Exception:
                                    pass

                            st.session_state.quiz_results[index] = {
                                "concept_id": cid,
                                "is_correct": is_correct,
                                "confidence": confidence,
                                "priority": confidence_priority(is_correct, confidence),
                                "question": question.get("question", ""),
                                "wrong_ans": selected_answer,
                                "correct_ans": options[correct_index],
                                "margin_note": margin_note,
                            }
                            st.rerun()

                    if saved_result:
                        if saved_result["is_correct"]:
                            st.success("Correct answer!")
                        else:
                            st.error(
                                "Incorrect answer. "
                                f"Correct answer: {saved_result['correct_ans']}"
                            )
                        if saved_result.get("margin_note"):
                            st.info(f"📝 AI Margin Note:\n{saved_result['margin_note']}")

            st.divider()

            nav_col1, nav_col2, nav_col3 = st.columns([1, 1, 1])
            with nav_col1:
                if st.button(
                    "⬅️ Back to Questions",
                    key="quiz_prev_page",
                    disabled=(current_page == 0),
                    use_container_width=True,
                ):
                    st.session_state.quiz_page = current_page - 1
                    st.rerun()

            with nav_col2:
                st.markdown(
                    f"<div style='text-align:center; padding-top:10px; font-weight:700;'>"
                    f"Page {current_page + 1} of {total_quiz_pages}"
                    f"</div>",
                    unsafe_allow_html=True,
                )

            with nav_col3:
                if st.button(
                    "Next ➡️",
                    key="quiz_next_page",
                    disabled=(current_page >= total_quiz_pages - 1),
                    use_container_width=True,
                ):
                    st.session_state.quiz_page = current_page + 1
                    st.rerun()

            st.divider()

            if st.button("Generate New Quiz"):

                st.session_state.questions = []
                st.session_state.quiz_generated = False
                st.session_state.quiz_page = 0
                st.session_state.quiz_answers = {}
                st.session_state.quiz_results = {}

                st.rerun()

    show_back_button()


# ================= REVISION BOOKLET =================

elif st.session_state.page == "Revision Booklet":

    st.title("Revision Booklet")

    st.write("Your personalized revision material.")

    if st.session_state.analysis_done:

        st.success(
            f"Analyzed Lecture: {st.session_state.lecture_name}"
        )

        st.write(
            f"Extracted Concepts: {len(st.session_state.concepts)}"
        )

        default_title = f"ملخص مراجعة: {Path(st.session_state.lecture_name or 'Lecture').stem}"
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

        col_opt1, col_opt2 = st.columns(2)
        with col_opt1:
            include_crops = st.checkbox(
                "Include PDF Snippets (pdf_slicer)",
                value=True,
                key="booklet_include_crops",
            )
        with col_opt2:
            include_margin_notes = st.checkbox(
                "Include AI Margin Notes for Wrong Answers",
                value=True,
                key="booklet_include_notes",
            )

        if st.button("Generate Revision Booklet PDF", key="compile_booklet_btn"):
            with st.spinner("Slicing PDF snippets and compiling study guide..."):
                try:
                    from pdf_compiler import compile_study_guide_pdf

                    data = _build_study_guide_data(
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
                    st.success(f"Revision Booklet generated: {compiled_path.name}")
                except OSError as exc:
                    st.error(
                        "WeasyPrint system libraries (GTK3 / libgobject-2.0-0) "
                        "are missing on this machine, so the PDF could not be rendered. "
                        f"Details: {exc}"
                    )
                except Exception as exc:
                    st.error(f"PDF Compilation Error: {exc}")

        compiled_pdf = st.session_state.compiled_pdf_path
        if compiled_pdf and Path(compiled_pdf).exists():
            with open(compiled_pdf, "rb") as pdf_file:
                st.download_button(
                    label="Download Revision Booklet PDF",
                    data=pdf_file.read(),
                    file_name=Path(compiled_pdf).name,
                    mime="application/pdf",
                    key="download_booklet_btn",
                )

        show_concepts()

    else:

        st.warning(
            "Analyze a lecture first to prepare your revision material."
        )

    show_back_button()


# ================= SMART LEARNING =================

elif st.session_state.page == "Smart Learning":

    st.title("Smart Learning")

    st.write("Welcome to your personalized learning space!")

    st.markdown("""
    <div class="metric-card">
        <h2>Learn Smarter</h2>
        <p>
            Focus on the concepts that need more attention
            and improve your understanding.
        </p>
    </div>
    """, unsafe_allow_html=True)

    st.subheader("Your Learning Progress")

    if st.session_state.analysis_done:

        st.success(
            f"Current Lecture: {st.session_state.lecture_name}"
        )

        st.metric(
            "Concepts Identified",
            len(st.session_state.concepts)
        )

        error_rates = _compute_concept_error_rates()

        if (
            _is_db_connected()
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
                        st.write(
                            f"📊 **{m['concept_name']}** — "
                            f"Score: {m['mastery_score']:.1f}% | "
                            f"Attempts: {m['attempts']} | "
                            f"Status: `{m['status']}`"
                        )
                    st.divider()

                before_after = db_manager.get_before_after(
                    st.session_state.student_id,
                    st.session_state.doc_id,
                )
                if before_after:
                    st.subheader("Before vs After Revision Progress")
                    for ba in before_after:
                        b_score = ba.get("before_score")
                        a_score = ba.get("after_score")
                        imp = ba.get("improvement")
                        b_txt = f"{b_score:.1f}%" if b_score is not None else "N/A"
                        a_txt = f"{a_score:.1f}%" if a_score is not None else "N/A"
                        imp_txt = f" ({imp:+.1f}%)" if imp is not None else ""
                        st.write(
                            f"📈 **{ba['concept_name']}** — "
                            f"Before: {b_txt} → After: {a_txt}{imp_txt}"
                        )
                    st.divider()
            except Exception:
                pass

        st.write("Concepts detected in your lecture:")

        for concept in st.session_state.concepts:
            cid = concept.get("concept_id")
            rate = error_rates.get(cid)
            if rate is not None:
                st.write(
                    f"📘 {concept.get('concept_name', 'Concept')} — "
                    f"Error Rate: {rate * 100:.0f}%"
                )
            else:
                st.write(
                    f"📘 {concept.get('concept_name', 'Concept')}"
                )

        if st.session_state.quiz_results:
            st.divider()
            st.subheader("Prioritized Review Queue (AI Confidence Analysis)")

            priority_labels = {
                1: "🔴 High Priority (Wrong + Sure)",
                2: "🟠 Medium Priority (Wrong + Unsure/Guess)",
                3: "🟡 Review Guess (Correct + Guess)",
                4: "🟢 Mastered (Correct + Sure)",
            }

            ordered_results = sort_by_confidence_priority(
                list(st.session_state.quiz_results.values())
            )
            for item in ordered_results:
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
                        st.info(f"📝 AI Margin Note:\n{item['margin_note']}")

        pdf_path = st.session_state.pdf_path
        if pdf_path and Path(pdf_path).exists() and st.session_state.total_pages > 0:
            st.divider()
            st.subheader("PDF Error-Rate Heatmap")

            selected_page = st.number_input(
                "Select Page Number",
                min_value=1,
                max_value=int(st.session_state.total_pages),
                value=1,
                step=1,
                key="heatmap_page_select",
            )

            if st.button("Generate Page Heatmap", key="generate_heatmap_btn"):
                # Combine DB per-concept error rates (0..100 -> 0..1) with session quiz error rates.
                combined_concept_rates: dict[int, float] = dict(error_rates)
                if _is_db_connected() and st.session_state.doc_id:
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
                        "error_rate": block_error_map.get(
                            int(block["block_index"]), 0.0
                        ),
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
                            pdf_path,
                            int(selected_page),
                            regions,
                            out_img,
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

        st.info(
            "Upload and analyze a lecture to start "
            "your personalized learning journey."
        )

    show_back_button()