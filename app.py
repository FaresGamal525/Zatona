import streamlit as st
import tempfile
from pathlib import Path

from pdf_slicer import extract_blocks
from ai_engine import (
    classify_blocks_into_concepts,
    generate_quiz,
)


# ================= PAGE CONFIG =================

st.set_page_config(
    page_title="Zatona | AI Learning",
    page_icon="📚",
    layout="wide"
)


# ================= SESSION STATE =================

defaults = {
    "page": "Home",
    "lecture_name": None,
    "total_pages": 0,
    "blocks": [],
    "concepts": [],
    "questions": [],
    "quiz_generated": False,
    "quiz_answers": {},
    "analysis_done": False,
}

for key, value in defaults.items():
    if key not in st.session_state:
        st.session_state[key] = value


# ================= HELPER FUNCTIONS =================

def reset_lecture():
    """Clear the previous lecture data."""

    st.session_state.lecture_name = None
    st.session_state.total_pages = 0
    st.session_state.blocks = []
    st.session_state.concepts = []
    st.session_state.questions = []
    st.session_state.quiz_generated = False
    st.session_state.quiz_answers = {}
    st.session_state.analysis_done = False


def analyze_lecture(uploaded_file, use_mock=True):
    """
    Save the uploaded PDF temporarily,
    extract its blocks, and classify them into concepts.
    """

    temp_path = None

    try:
        # Save uploaded PDF to a temporary file.
        with tempfile.NamedTemporaryFile(
            delete=False,
            suffix=".pdf"
        ) as temp_file:

            temp_file.write(uploaded_file.getvalue())
            temp_path = Path(temp_file.name)

        # Call Omar's PDF extraction function.
        total_pages, blocks = extract_blocks(temp_path)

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

        # Save results in Streamlit session state.
        st.session_state.lecture_name = uploaded_file.name
        st.session_state.total_pages = total_pages
        st.session_state.blocks = blocks
        st.session_state.concepts = concepts
        st.session_state.questions = []
        st.session_state.quiz_generated = False
        st.session_state.quiz_answers = {}
        st.session_state.analysis_done = True

        return True

    finally:
        # Delete the temporary file after extraction.
        if temp_path and temp_path.exists():
            temp_path.unlink(missing_ok=True)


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

[data-testid="stSidebar"] * {
    color: white;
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

    use_mock = st.checkbox(
        "Use Mock Mode",
        value=True,
        help=(
            "Mock Mode uses sample AI results without requiring "
            "a Gemini API key. Turn it off to use Gemini."
        )
    )

    if use_mock:
        st.info("Demo Mode is ON")
    else:
        st.info("Gemini AI Mode is ON")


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

            if st.button("Generate Quiz"):

                with st.spinner("Generating questions..."):

                    try:

                        questions = generate_quiz(
                            st.session_state.concepts,
                            per_concept=5,
                            use_mock=use_mock
                        )

                        st.session_state.questions = questions
                        st.session_state.quiz_generated = True
                        st.session_state.quiz_answers = {}

                        st.success("Quiz generated successfully!")

                        st.rerun()

                    except Exception as e:

                        st.error(f"Quiz Generation Error: {e}")

        else:

            questions = st.session_state.questions

            st.subheader("Your Quiz")

            st.write(
                f"Total Questions: {len(questions)}"
            )

            for index, question in enumerate(questions):

                st.markdown("---")

                st.markdown(
                    f"### Question {index + 1}"
                )

                st.write(question["question"])

                options = question["options"]

                selected_answer = st.radio(
                    "Choose your answer:",
                    options,
                    key=f"quiz_question_{index}",
                    index=None
                )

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

                        if selected_index == correct_index:

                            st.success("Correct answer!")

                        else:

                            st.error(
                                "Incorrect answer. "
                                f"Correct answer: "
                                f"{options[correct_index]}"
                            )

            st.divider()

            if st.button("Generate New Quiz"):

                st.session_state.questions = []
                st.session_state.quiz_generated = False
                st.session_state.quiz_answers = {}

                st.rerun()

    show_back_button()


# ================= REVISION BOOKLET =================

elif st.session_state.page == "Revision Booklet":

    st.title("Revision Booklet")

    st.write("Your personalized revision material.")

    st.info(
        "PDF Compiler integration will be added "
        "when Elsayed's pdf_compiler.py is ready."
    )

    if st.session_state.analysis_done:

        st.success(
            f"Analyzed Lecture: {st.session_state.lecture_name}"
        )

        st.write(
            f"Extracted Concepts: {len(st.session_state.concepts)}"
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

        st.write("Concepts detected in your lecture:")

        for concept in st.session_state.concepts:

            st.write(
                f"📘 {concept.get('concept_name', 'Concept')}"
            )

        st.info(
            "Mastery tracking and weak-concept detection "
            "will be connected in the next integration stage."
        )

    else:

        st.info(
            "Upload and analyze a lecture to start "
            "your personalized learning journey."
        )

    show_back_button()