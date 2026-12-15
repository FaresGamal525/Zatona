"""Unit tests for ai_engine.py option shuffling and source-language matching."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

import ai_engine


class TestLanguageDetectionAndPrompts(unittest.TestCase):
    """Verify PDF/source language detection and system prompt rules."""

    def test_detect_dominant_language(self) -> None:
        self.assertEqual(
            ai_engine._detect_dominant_language(["مقدمة في قواعد البيانات العلائقية"]),
            "Arabic",
        )
        self.assertEqual(
            ai_engine._detect_dominant_language(
                ["تُستخدم خوارزمية QuickSort لفرز البيانات بكفاءة عالية في الذاكرة."]
            ),
            "Arabic",
        )
        self.assertEqual(
            ai_engine._detect_dominant_language(
                ["Database normalization reduces redundancy and improves data integrity."]
            ),
            "English",
        )
        self.assertEqual(
            ai_engine._detect_dominant_language(
                [
                    "Database normalization reduces redundancy and improves data integrity across relational tables. (ملاحظة)"
                ]
            ),
            "English",
        )
        self.assertEqual(ai_engine._detect_dominant_language(["", "12345"]), "English")

    def test_quiz_system_prompt_matches_arabic_and_english_inputs(self) -> None:
        arabic_concepts = [
            {
                "concept_id": 1,
                "concept_name": "التطبيع في قواعد البيانات",
                "summary": "تنظيم الجداول لتقليل التكرار.",
                "context_text": "يهدف التطبيع إلى تقليل تكرار البيانات وضمان سلامتها المرجعية.",
            }
        ]
        english_concepts = [
            {
                "concept_id": 2,
                "concept_name": "Database Normalization",
                "summary": "Organizing tables to minimize redundancy.",
                "context_text": "Normalization reduces data redundancy and prevents update anomalies in relational databases.",
            }
        ]
        predominantly_english_concepts = [
            {
                "concept_id": 3,
                "concept_name": "Indexing (الفهرسة)",
                "summary": "Speeds up SELECT queries using B-Trees.",
                "context_text": "An index is a data structure that improves the speed of data retrieval operations on a database table.",
            }
        ]

        captured_calls: list[dict[str, object]] = []

        def fake_invoke_target(target, prompt, schema=None, system_instruction=None):
            captured_calls.append(
                {
                    "prompt": prompt,
                    "system_instruction": system_instruction,
                }
            )
            payload = {
                "questions": [
                    {
                        "concept_id": 1 if "التطبيع" in prompt else (2 if "Normalization" in prompt else 3),
                        "question": f"Sample question {i}",
                        "options": [
                            f"Correct answer {i}",
                            f"Wrong A {i}",
                            f"Wrong B {i}",
                            f"Wrong C {i}",
                        ],
                        "correct_index": 0,
                    }
                    for i in range(4)
                ]
            }
            return json.dumps(payload)

        fake_targets = [
            ai_engine._ProviderTarget(
                provider="openai",
                api_key="test-key",
                model="test-model",
                base_url="https://example.com/v1",
            )
        ]

        with (
            patch.object(ai_engine, "_get_candidate_targets", return_value=fake_targets),
            patch.object(ai_engine, "_invoke_target", side_effect=fake_invoke_target),
        ):
            ai_engine.generate_quiz(arabic_concepts, per_concept=4)
            ai_engine.generate_quiz(english_concepts, per_concept=4)
            ai_engine.generate_quiz(predominantly_english_concepts, per_concept=4)

        self.assertEqual(len(captured_calls), 3)
        ar_sys = str(captured_calls[0]["system_instruction"])
        en_sys = str(captured_calls[1]["system_instruction"])
        mixed_en_sys = str(captured_calls[2]["system_instruction"])

        self.assertIn("Detected source language: Arabic", ar_sys)
        self.assertIn("completely in Arabic", ar_sys)
        self.assertIn("Detected source language: English", en_sys)
        self.assertIn("completely in English", en_sys)
        self.assertIn("Detected source language: English", mixed_en_sys)

    def test_classification_system_prompt_matches_source_language(self) -> None:
        captured: list[str] = []

        def fake_invoke_target(target, prompt, schema=None, system_instruction=None):
            captured.append(str(system_instruction or ""))
            return json.dumps(
                {
                    "concepts": [
                        {
                            "concept_name": "Concept",
                            "summary": "Summary",
                            "block_indices": [0],
                        }
                    ]
                }
            )

        fake_targets = [
            ai_engine._ProviderTarget(
                provider="gemini",
                api_key="test-key",
                model="gemini-2.5-flash",
            )
        ]

        with (
            patch.object(ai_engine, "_get_candidate_targets", return_value=fake_targets),
            patch.object(ai_engine, "_invoke_target", side_effect=fake_invoke_target),
        ):
            ai_engine.classify_blocks_into_concepts(
                [{"block_index": 0, "page_num": 1, "text": "الذكاء الاصطناعي وتعلم الآلة"}]
            )
            ai_engine.classify_blocks_into_concepts(
                [{"block_index": 0, "page_num": 1, "text": "Artificial intelligence and machine learning"}]
            )

        self.assertIn("Detected source language: Arabic", captured[0])
        self.assertIn("Detected source language: English", captured[1])

    def test_margin_note_not_hardcoded_to_arabic(self) -> None:
        captured: list[dict[str, str]] = []

        def fake_invoke_target(target, prompt, schema=None, system_instruction=None):
            captured.append(
                {
                    "prompt": prompt,
                    "system": str(system_instruction or ""),
                }
            )
            return "Line 1\nLine 2"

        fake_targets = [
            ai_engine._ProviderTarget(
                provider="openai",
                api_key="test-key",
                model="test-model",
                base_url="https://example.com/v1",
            )
        ]

        with (
            patch.object(ai_engine, "_get_candidate_targets", return_value=fake_targets),
            patch.object(ai_engine, "_invoke_target", side_effect=fake_invoke_target),
        ):
            ai_engine.generate_margin_note(
                question="What is normalization?",
                wrong_ans="Duplicating data",
                correct_ans="Reducing redundancy",
                source_text="Normalization reduces redundancy in relational tables.",
            )
            ai_engine.generate_margin_note(
                question="ما هو التطبيع؟",
                wrong_ans="تكرار البيانات",
                correct_ans="تقليل التكرار",
                source_text="التطبيع يقلل تكرار البيانات في الجداول العلائقية.",
            )

        self.assertNotIn("in Arabic", captured[0]["prompt"])
        self.assertIn("strictly in English", captured[0]["prompt"])
        self.assertIn("Detected source language: English", captured[0]["system"])
        self.assertIn("باللغة العربية فقط", captured[1]["prompt"])
        self.assertIn("Detected source language: Arabic", captured[1]["system"])

        en_fallback = ai_engine._fallback_margin_note(
            "Wrong choice",
            "Right choice",
            "English lecture reference text.",
        )
        self.assertIn("The correct answer is (Right choice)", en_fallback)

        ar_fallback = ai_engine._fallback_margin_note(
            "إجابة خاطئة",
            "إجابة صحيحة",
            "نص المحاضرة المرجعي باللغة العربية.",
        )
        self.assertIn("الإجابة الصحيحة هي (إجابة صحيحة)", ar_fallback)


class TestOptionShuffling(unittest.TestCase):
    """Verify options are randomly shuffled and correct_index/correct_answer stay accurate."""

    def test_shuffle_distributes_correct_index_and_preserves_correct_answer(self) -> None:
        base_questions = [
            {
                "concept_id": 1,
                "question": f"Q{i}",
                "options": [
                    f"TRUE_ANSWER_{i}",
                    f"DISTRACTOR_A_{i}",
                    f"DISTRACTOR_B_{i}",
                    f"DISTRACTOR_C_{i}",
                ],
                "correct_index": 0,
                "correct_answer": f"TRUE_ANSWER_{i}",
            }
            for i in range(40)
        ]

        shuffled = ai_engine._shuffle_question_options(base_questions)
        observed_indices = set()
        for i, q in enumerate(shuffled):
            idx = q["correct_index"]
            observed_indices.add(idx)
            self.assertEqual(q["options"][idx], f"TRUE_ANSWER_{i}")
            self.assertEqual(q["correct_answer"], f"TRUE_ANSWER_{i}")
            self.assertEqual(
                set(q["options"]),
                set(base_questions[i]["options"]),
            )

        self.assertEqual(observed_indices, {0, 1, 2, 3})

    def test_generate_quiz_shuffles_even_when_llm_always_puts_answer_first(self) -> None:
        concepts = [
            {
                "concept_id": idx,
                "concept_name": f"Concept {idx}",
                "summary": "English summary",
                "context_text": "English context text for quiz generation.",
            }
            for idx in range(1, 5)
        ]

        def fake_invoke_target(target, prompt, schema=None, system_instruction=None):
            marker = "Concepts:\n"
            batch_concepts = json.loads(prompt.split(marker, 1)[1])
            questions = []
            for concept in batch_concepts:
                cid = concept["concept_id"]
                for qn in range(5):
                    questions.append(
                        {
                            "concept_id": cid,
                            "question": f"Question {cid}-{qn}",
                            "options": [
                                f"CORRECT_{cid}_{qn}",
                                f"WRONG1_{cid}_{qn}",
                                f"WRONG2_{cid}_{qn}",
                                f"WRONG3_{cid}_{qn}",
                            ],
                            "correct_index": 0,
                        }
                    )
            return json.dumps({"questions": questions})

        fake_targets = [
            ai_engine._ProviderTarget(
                provider="openai",
                api_key="test-key",
                model="test-model",
                base_url="https://example.com/v1",
            )
        ]

        with (
            patch.object(ai_engine, "_get_candidate_targets", return_value=fake_targets),
            patch.object(ai_engine, "_invoke_target", side_effect=fake_invoke_target),
        ):
            generated = ai_engine.generate_quiz(concepts, per_concept=5)

        self.assertEqual(len(generated), 20)
        indices = set()
        for q in generated:
            idx = q["correct_index"]
            indices.add(idx)
            self.assertTrue(q["options"][idx].startswith("CORRECT_"))

        self.assertGreater(len(indices), 1)
        self.assertIn(0, indices | {0})  # sanity check; main check is >1 distinct positions

    def test_mock_quiz_shuffles_and_matches_language(self) -> None:
        ar_concepts = [
            {
                "concept_id": 1,
                "concept_name": "التجزئة",
                "summary": "ملخص عربي",
                "context_text": "نص المحاضرة باللغة العربية عن التجزئة.",
            }
        ]
        ar_questions = ai_engine.generate_quiz(ar_concepts, per_concept=12, use_mock=True)
        ar_indices = set()
        for q in ar_questions:
            self.assertRegex(q["question"], r"[\u0600-\u06FF]")
            idx = q["correct_index"]
            ar_indices.add(idx)
            self.assertIn("عبارة دقيقة", q["options"][idx])
        self.assertGreater(len(ar_indices), 1)

        en_concepts = [
            {
                "concept_id": 2,
                "concept_name": "Hashing",
                "summary": "English summary",
                "context_text": "English lecture text about hash tables.",
            }
        ]
        en_questions = ai_engine.generate_quiz(en_concepts, per_concept=12, use_mock=True)
        en_indices = set()
        for q in en_questions:
            self.assertNotRegex(q["question"], r"[\u0600-\u06FF]")
            idx = q["correct_index"]
            en_indices.add(idx)
            self.assertIn("Accurate statement", q["options"][idx])
        self.assertGreater(len(en_indices), 1)


class TestProviderSystemInstructionForwarding(unittest.TestCase):
    """Verify system_instruction is forwarded to both Gemini and OpenAI-compatible clients."""

    def test_invoke_gemini_passes_system_instruction(self) -> None:
        mock_client = MagicMock()
        mock_response = MagicMock()
        mock_response.text = '{"questions": []}'
        mock_client.models.generate_content.return_value = mock_response

        target = ai_engine._ProviderTarget(
            provider="gemini",
            api_key="key",
            model="gemini-2.5-flash",
        )
        with patch.object(ai_engine, "_get_client", return_value=mock_client):
            ai_engine._invoke_gemini(
                target,
                "user prompt",
                schema={"type": "object"},
                system_instruction="STRICT SYSTEM RULE",
            )

        kwargs = mock_client.models.generate_content.call_args.kwargs
        self.assertEqual(kwargs["config"]["system_instruction"], "STRICT SYSTEM RULE")

    def test_invoke_openai_compatible_passes_system_instruction(self) -> None:
        captured_payloads: list[dict[str, object]] = []

        class FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self) -> bytes:
                return json.dumps(
                    {"choices": [{"message": {"content": '{"questions": []}'}}]}
                ).encode("utf-8")

        def fake_urlopen(req, timeout=45.0):
            captured_payloads.append(json.loads(req.data.decode("utf-8")))
            return FakeResp()

        target = ai_engine._ProviderTarget(
            provider="openai",
            api_key="key",
            model="gpt-4o-mini",
            base_url="https://api.openai.com/v1",
        )
        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            ai_engine._invoke_openai_compatible(
                target,
                "user prompt",
                schema={"type": "object"},
                system_instruction="STRICT SYSTEM RULE",
            )

        messages = captured_payloads[0]["messages"]
        self.assertEqual(messages[0]["role"], "system")
        self.assertIn("STRICT SYSTEM RULE", messages[0]["content"])
        self.assertEqual(messages[1]["role"], "user")


if __name__ == "__main__":
    unittest.main()
