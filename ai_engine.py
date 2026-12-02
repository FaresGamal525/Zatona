import json
import os
import time
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from google import genai
from google.genai.errors import ClientError, ServerError
from pydantic import BaseModel, Field, field_validator

load_dotenv(Path(__file__).resolve().parent / ".env")


class ConceptGroup(BaseModel):
    concept_name: str
    summary: str
    block_indices: list[int]


class ClassificationResult(BaseModel):
    concepts: list[ConceptGroup]


class QuizQuestionItem(BaseModel):
    concept_id: int | str
    question: str
    options: list[str] = Field(min_length=4, max_length=4)
    correct_index: int = Field(ge=0, le=3)

    @field_validator("options")
    @classmethod
    def validate_unique_options(cls, value: list[str]) -> list[str]:
        cleaned = [opt.strip() for opt in value]
        if len(set(cleaned)) != 4 or any(not opt for opt in cleaned):
            raise ValueError("Options must contain 4 non-empty distinct choices.")
        return cleaned


class QuizGenerationResult(BaseModel):
    questions: list[QuizQuestionItem]


def _get_client() -> genai.Client:
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise ValueError("GEMINI_API_KEY is missing in environment variables.")
    return genai.Client(api_key=api_key)


def _get_model_name() -> str:
    return os.getenv("GEMINI_MODEL", "gemini-2.5-flash")


def _get_mock_classification(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    valid_indices = [
        int(b["block_index"])
        for b in blocks
        if isinstance(b, dict) and "block_index" in b
    ]

    if not valid_indices:
        valid_indices = [0]

    mid = max(1, len(valid_indices) // 2)
    first_group = valid_indices[:mid]
    second_group = valid_indices[mid:]

    result = [
        {
            "concept_name": "Core Lecture Concepts",
            "summary": "Primary ideas and definitions extracted from the lecture blocks.",
            "block_indices": first_group,
        }
    ]

    if second_group:
        result.append(
            {
                "concept_name": "Supporting Details & Examples",
                "summary": "Additional explanations, examples, and applications from the lecture.",
                "block_indices": second_group,
            }
        )

    return result


def _get_mock_quiz(
    concepts: list[dict[str, Any]],
    per_concept: int = 5,
) -> list[dict[str, Any]]:
    questions: list[dict[str, Any]] = []

    for idx, concept in enumerate(concepts, start=1):
        concept_id = concept.get("concept_id", idx)
        concept_name = concept.get("concept_name", f"Concept {idx}")

        for q_num in range(1, per_concept + 1):
            questions.append(
                {
                    "concept_id": concept_id,
                    "question": (
                        f"[{concept_name}] Sample question #{q_num}: "
                        "Which statement best reflects this concept?"
                    ),
                    "options": [
                        f"Accurate statement about {concept_name} (A)",
                        f"Common misconception regarding {concept_name} (B)",
                        f"Unrelated detail from another topic (C)",
                        f"Incorrect inversion of {concept_name} (D)",
                    ],
                    "correct_index": 0,
                }
            )

    return questions


def _validate_classification_indices(
    concepts_data: list[dict[str, Any]],
    blocks: list[dict[str, Any]],
) -> None:
    available_indices = {
        int(b["block_index"])
        for b in blocks
        if isinstance(b, dict) and "block_index" in b
    }

    seen_indices: set[int] = set()

    for concept in concepts_data:
        indices = concept.get("block_indices", [])

        if not isinstance(indices, list) or len(indices) == 0:
            raise ValueError(
                f"Concept '{concept.get('concept_name')}' has no block_indices."
            )

        for raw_idx in indices:
            idx = int(raw_idx)

            if idx not in available_indices:
                raise ValueError(
                    f"block_index {idx} does not exist in extracted blocks."
                )

            if idx in seen_indices:
                raise ValueError(
                    f"Duplicate block_index {idx} found across concepts."
                )

            seen_indices.add(idx)


def _call_classification_api(
    blocks: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    client = _get_client()
    model_name = _get_model_name()

    compact_blocks = [
        {
            "block_index": int(b["block_index"]),
            "page_num": b.get("page_num", 1),
            "text": str(b.get("text", ""))[:600],
        }
        for b in blocks
        if isinstance(b, dict) and "block_index" in b
    ]

    prompt = (
        "Group the following lecture blocks into clear academic concepts.\n"
        "Rules:\n"
        "1. Every block_index must exist in the provided blocks.\n"
        "2. Never repeat the same block_index across different concepts.\n"
        "3. Provide a concise concept_name and a clear summary for each concept.\n\n"
        f"Blocks:\n{json.dumps(compact_blocks, ensure_ascii=False)}"
    )

    last_error: Exception | None = None

    for attempt in range(2):
        try:
            response = client.models.generate_content(
                model=model_name,
                contents=prompt,
                config={
                    "response_mime_type": "application/json",
                    "response_json_schema": ClassificationResult.model_json_schema(),
                },
            )

            parsed = ClassificationResult.model_validate_json(response.text)
            result_list = [item.model_dump() for item in parsed.concepts]

            _validate_classification_indices(result_list, blocks)
            return result_list

        except (
            ServerError,
            ClientError,
            ValueError,
            json.JSONDecodeError,
        ) as exc:
            last_error = exc

            if attempt == 0:
                time.sleep(1)
                continue

            raise ValueError(
                f"Classification failed after retry: {last_error}"
            ) from last_error

    raise ValueError(f"Classification failed: {last_error}")


def classify_blocks_into_concepts(
    blocks: list[dict[str, Any]],
    use_mock: bool = False,
) -> list[dict[str, Any]]:
    if use_mock:
        return _get_mock_classification(blocks)

    try:
        return _call_classification_api(blocks)
    except Exception as e:
        raise RuntimeError(f"Classification failed: {e}") from e


def _validate_quiz_questions(
    questions_data: list[dict[str, Any]],
    concepts: list[dict[str, Any]],
    per_concept: int,
) -> None:
    expected_ids = [
        c.get("concept_id", i + 1)
        for i, c in enumerate(concepts)
    ]

    counts_by_concept: dict[Any, int] = {
        cid: 0 for cid in expected_ids
    }

    for q in questions_data:
        cid = q.get("concept_id")
        options = q.get("options", [])
        correct_idx = q.get("correct_index")

        if cid not in counts_by_concept:
            raise ValueError(
                f"Unexpected concept_id '{cid}' in generated quiz."
            )

        if not isinstance(options, list) or len(options) != 4:
            raise ValueError(
                "Each question must have exactly 4 options."
            )

        if len({str(opt).strip() for opt in options}) != 4:
            raise ValueError(
                "All 4 options must be distinct."
            )

        if not isinstance(correct_idx, int) or not (0 <= correct_idx <= 3):
            raise ValueError(
                "correct_index must be an integer between 0 and 3."
            )

        counts_by_concept[cid] += 1

    for cid, count in counts_by_concept.items():
        if count != per_concept:
            raise ValueError(
                f"Expected {per_concept} questions for "
                f"concept_id={cid}, got {count}."
            )


def _call_quiz_api(
    concepts: list[dict[str, Any]],
    per_concept: int = 5,
) -> list[dict[str, Any]]:
    client = _get_client()
    model_name = _get_model_name()

    concept_payload = [
        {
            "concept_id": c.get("concept_id", idx + 1),
            "concept_name": c.get("concept_name", f"Concept {idx + 1}"),
            "summary": c.get("summary", ""),
            "context_text": str(
                c.get("context_text", c.get("text", ""))
            )[:800],
        }
        for idx, c in enumerate(concepts)
    ]

    prompt = (
        f"Generate exactly {per_concept} multiple-choice questions "
        "for EACH concept below "
        "(1 diagnostic question, 2 practice/training questions, "
        "and 2 re-test questions when per_concept=5).\n"
        "Strict rules:\n"
        "1. Use the exact concept_id from each concept.\n"
        "2. Each question must have 4 distinct options.\n"
        "3. correct_index must be an integer from 0 to 3.\n\n"
        f"Concepts:\n{json.dumps(concept_payload, ensure_ascii=False)}"
    )

    last_error: Exception | None = None

    for attempt in range(2):
        try:
            response = client.models.generate_content(
                model=model_name,
                contents=prompt,
                config={
                    "response_mime_type": "application/json",
                    "response_json_schema": QuizGenerationResult.model_json_schema(),
                },
            )

            parsed = QuizGenerationResult.model_validate_json(response.text)
            result_list = [item.model_dump() for item in parsed.questions]

            _validate_quiz_questions(
                result_list,
                concepts,
                per_concept,
            )

            return result_list

        except (
            ServerError,
            ClientError,
            ValueError,
            json.JSONDecodeError,
        ) as exc:
            last_error = exc

            if attempt == 0:
                time.sleep(1)
                continue

            raise ValueError(
                f"Quiz generation failed after retry: {last_error}"
            ) from last_error

    raise ValueError(f"Quiz generation failed: {last_error}")


def generate_quiz(
    concepts: list[dict[str, Any]],
    per_concept: int = 5,
    use_mock: bool = False,
) -> list[dict[str, Any]]:
    if not concepts:
        return []

    if use_mock:
        return _get_mock_quiz(concepts, per_concept)

    try:
        return _call_quiz_api(concepts, per_concept)
    except Exception as e:
        raise RuntimeError(
            f"Gemini quiz generation failed: {e}"
        ) from e


def _fallback_margin_note(
    wrong_ans: str,
    correct_ans: str,
    source_text: str,
) -> str:
    clean_source = " ".join((source_text or "").split())
    snippet = clean_source[:140] + (
        "..." if len(clean_source) > 140 else ""
    )

    line1 = (
        f"الإجابة الصحيحة هي ({correct_ans}) "
        f"بدلاً من ({wrong_ans})."
    )

    line2 = (
        f"راجع المرجع: {snippet}"
        if snippet
        else "راجع شرح المفهوم في المحاضرة لتثبيت الفكرة."
    )

    return f"{line1}\n{line2}"


def generate_margin_note(
    question: str,
    wrong_ans: str,
    correct_ans: str,
    source_text: str,
) -> str:
    fallback = _fallback_margin_note(
        wrong_ans,
        correct_ans,
        source_text,
    )

    if not (question or "").strip() and not (source_text or "").strip():
        return fallback

    prompt = (
        "Write a concise study margin note in Arabic in 2 short lines max.\n"
        "Explain briefly why the student's wrong answer is incorrect "
        "compared to the correct answer based strictly on the source text.\n"
        f"Question: {question}\n"
        f"Wrong answer: {wrong_ans}\n"
        f"Correct answer: {correct_ans}\n"
        f"Source text: {(source_text or '')[:1500]}"
    )

    try:
        client = _get_client()
        model_name = _get_model_name()

        response = client.models.generate_content(
            model=model_name,
            contents=prompt,
        )

        text = (getattr(response, "text", None) or "").strip()

        if not text:
            return fallback

        lines = [
            line.strip()
            for line in text.splitlines()
            if line.strip()
        ]

        return "\n".join(lines[:2]) if lines else fallback

    except Exception:
        return fallback


def confidence_priority(
    is_correct: bool,
    confidence: str | None,
) -> int:
    conf = (confidence or "").strip().lower()

    if not is_correct and conf == "sure":
        return 1

    if not is_correct and conf in {"unsure", "guess"}:
        return 2

    if is_correct and conf == "guess":
        return 3

    return 4


def sort_by_confidence_priority(
    items: list[dict],
) -> list[dict]:
    return sorted(
        items,
        key=lambda item: confidence_priority(
            bool(item.get("is_correct")),
            item.get("confidence"),
        ),
    )