-- =============================================================================
-- Adaptive PDF Compiler (Zatona) - PostgreSQL Database Schema
-- =============================================================================
-- 8 Core Tables:
--   1. students
--   2. documents
--   3. concepts
--   4. content_blocks
--   5. questions
--   6. question_options
--   7. quizzes
--   8. quiz_answers
--
-- View:
--   - v_concept_mastery (calculates student mastery per concept from last 5 answers)
-- =============================================================================

-- 1. Students
CREATE TABLE IF NOT EXISTS students (
    student_id    SERIAL PRIMARY KEY,
    name          VARCHAR(150) NOT NULL,
    email         VARCHAR(255) NOT NULL UNIQUE,
    password_hash VARCHAR(255) NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 2. Documents (PDF lectures)
CREATE TABLE IF NOT EXISTS documents (
    doc_id       SERIAL PRIMARY KEY,
    student_id   INTEGER REFERENCES students(student_id) ON DELETE SET NULL,
    title        VARCHAR(255) NOT NULL,
    file_path    TEXT NOT NULL,
    total_pages  INTEGER NOT NULL CHECK (total_pages > 0),
    uploaded_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 3. Concepts (extracted from documents)
CREATE TABLE IF NOT EXISTS concepts (
    concept_id    SERIAL PRIMARY KEY,
    doc_id        INTEGER NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    concept_name  VARCHAR(255) NOT NULL,
    is_approved   BOOLEAN NOT NULL DEFAULT FALSE,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_concept_per_doc UNIQUE (doc_id, concept_name)
);

-- 4. Content Blocks (text chunks + bounding boxes from PDF pages)
CREATE TABLE IF NOT EXISTS content_blocks (
    block_id     SERIAL PRIMARY KEY,
    concept_id   INTEGER NOT NULL REFERENCES concepts(concept_id) ON DELETE CASCADE,
    block_index  INTEGER NOT NULL DEFAULT 0 CHECK (block_index >= 0),
    page_num     INTEGER NOT NULL CHECK (page_num >= 1),
    text         TEXT NOT NULL,
    bbox         JSONB NOT NULL,
    CONSTRAINT chk_bbox_array CHECK (
        jsonb_typeof(bbox) = 'array' AND jsonb_array_length(bbox) = 4
    )
);

-- 5. Questions (generated for concepts)
CREATE TABLE IF NOT EXISTS questions (
    question_id     SERIAL PRIMARY KEY,
    concept_id      INTEGER NOT NULL REFERENCES concepts(concept_id) ON DELETE CASCADE,
    question_text   TEXT NOT NULL,
    question_type   VARCHAR(50) NOT NULL DEFAULT 'mcq'
                    CHECK (question_type IN ('mcq', 'true_false', 'short_answer')),
    correct_answer  TEXT,
    is_approved     BOOLEAN NOT NULL DEFAULT FALSE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 6. Question Options (choices for each question)
CREATE TABLE IF NOT EXISTS question_options (
    option_id    SERIAL PRIMARY KEY,
    question_id  INTEGER NOT NULL REFERENCES questions(question_id) ON DELETE CASCADE,
    option_text  TEXT NOT NULL,
    is_correct   BOOLEAN NOT NULL DEFAULT FALSE
);

-- Ensure at most one correct option per question
CREATE UNIQUE INDEX IF NOT EXISTS uq_question_single_correct_option
    ON question_options (question_id)
    WHERE is_correct = TRUE;

-- 7. Quizzes (quiz sessions taken by students)
CREATE TABLE IF NOT EXISTS quizzes (
    quiz_id     SERIAL PRIMARY KEY,
    student_id  INTEGER NOT NULL REFERENCES students(student_id) ON DELETE CASCADE,
    doc_id      INTEGER NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    quiz_type   VARCHAR(50) NOT NULL
                CHECK (quiz_type IN (
                    'pre_revision', 'post_revision',
                    'before', 'after',
                    'diagnostic', 'practice', 'revision'
                )),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 8. Quiz Answers (student responses, confidence, and margin notes)
CREATE TABLE IF NOT EXISTS quiz_answers (
    answer_id           SERIAL PRIMARY KEY,
    quiz_id             INTEGER NOT NULL REFERENCES quizzes(quiz_id) ON DELETE CASCADE,
    student_id          INTEGER NOT NULL REFERENCES students(student_id) ON DELETE CASCADE,
    question_id         INTEGER NOT NULL REFERENCES questions(question_id) ON DELETE CASCADE,
    selected_option_id  INTEGER REFERENCES question_options(option_id) ON DELETE SET NULL,
    is_correct          BOOLEAN NOT NULL,
    confidence          VARCHAR(20)
                        CHECK (confidence IS NULL OR confidence IN ('sure', 'unsure', 'guess')),
    margin_note         TEXT,
    answered_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_answer_per_quiz_question UNIQUE (quiz_id, question_id)
);

-- Preserve existing quiz_answers rows if upgrading an existing table without student_id
ALTER TABLE quiz_answers
    ADD COLUMN IF NOT EXISTS student_id INTEGER REFERENCES students(student_id) ON DELETE CASCADE;

UPDATE quiz_answers qa
SET student_id = qz.student_id
FROM quizzes qz
WHERE qa.quiz_id = qz.quiz_id
  AND qa.student_id IS NULL;

ALTER TABLE quiz_answers
    ALTER COLUMN student_id SET NOT NULL;

-- =============================================================================
-- Indexes for Query Performance
-- =============================================================================

CREATE INDEX IF NOT EXISTS idx_documents_student_id
    ON documents (student_id);

CREATE INDEX IF NOT EXISTS idx_concepts_doc_id
    ON concepts (doc_id);

CREATE INDEX IF NOT EXISTS idx_concepts_doc_approved
    ON concepts (doc_id, is_approved);

CREATE INDEX IF NOT EXISTS idx_content_blocks_concept_id
    ON content_blocks (concept_id);

CREATE INDEX IF NOT EXISTS idx_content_blocks_concept_page
    ON content_blocks (concept_id, page_num, block_index);

CREATE INDEX IF NOT EXISTS idx_questions_concept_id
    ON questions (concept_id);

CREATE INDEX IF NOT EXISTS idx_questions_concept_approved
    ON questions (concept_id, is_approved);

CREATE INDEX IF NOT EXISTS idx_question_options_question_id
    ON question_options (question_id);

CREATE INDEX IF NOT EXISTS idx_quizzes_student_doc
    ON quizzes (student_id, doc_id);

CREATE INDEX IF NOT EXISTS idx_quizzes_student_doc_type
    ON quizzes (student_id, doc_id, quiz_type);

CREATE INDEX IF NOT EXISTS idx_quiz_answers_quiz_id
    ON quiz_answers (quiz_id);

CREATE INDEX IF NOT EXISTS idx_quiz_answers_student_id
    ON quiz_answers (student_id);

CREATE INDEX IF NOT EXISTS idx_quiz_answers_question_id
    ON quiz_answers (question_id);

CREATE INDEX IF NOT EXISTS idx_quiz_answers_answered_at
    ON quiz_answers (answered_at DESC);

-- =============================================================================
-- View: v_concept_mastery
-- Calculates each student's mastery per concept based on their last 5 answers.
-- Status rules (default threshold = 70%):
--   - Untested     : 0 attempts
--   - Insufficient : 1 or 2 attempts (< 3)
--   - Weak         : >= 3 attempts AND mastery_score < 70%
--   - Good         : >= 3 attempts AND mastery_score >= 70%
-- =============================================================================

CREATE OR REPLACE VIEW v_concept_mastery AS
WITH ranked_answers AS (
    SELECT
        qa.student_id,
        q.concept_id,
        qa.answer_id,
        qa.is_correct,
        ROW_NUMBER() OVER (
            PARTITION BY qa.student_id, q.concept_id
            ORDER BY qa.answered_at DESC, qa.answer_id DESC
        ) AS rn
    FROM quiz_answers qa
    JOIN questions q ON q.question_id = qa.question_id
),
last_five AS (
    SELECT
        student_id,
        concept_id,
        answer_id,
        is_correct
    FROM ranked_answers
    WHERE rn <= 5
)
SELECT
    s.student_id,
    c.doc_id,
    c.concept_id,
    c.concept_name,
    COUNT(lf.answer_id)::INTEGER AS attempts,
    COALESCE(SUM(CASE WHEN NOT lf.is_correct THEN 1 ELSE 0 END), 0)::INTEGER AS wrong_count,
    CASE
        WHEN COUNT(lf.answer_id) = 0 THEN 0.00
        ELSE ROUND(
            (SUM(CASE WHEN lf.is_correct THEN 1 ELSE 0 END)::NUMERIC / COUNT(lf.answer_id)) * 100.0,
            2
        )
    END AS mastery_score,
    CASE
        WHEN COUNT(lf.answer_id) = 0 THEN 'Untested'
        WHEN COUNT(lf.answer_id) < 3 THEN 'Insufficient'
        WHEN (SUM(CASE WHEN lf.is_correct THEN 1 ELSE 0 END)::NUMERIC / COUNT(lf.answer_id)) * 100.0 < 70.0
            THEN 'Weak'
        ELSE 'Good'
    END AS status
FROM students s
CROSS JOIN concepts c
LEFT JOIN last_five lf
    ON lf.student_id = s.student_id
   AND lf.concept_id = c.concept_id
GROUP BY s.student_id, c.doc_id, c.concept_id, c.concept_name;

