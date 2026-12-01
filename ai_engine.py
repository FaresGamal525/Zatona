import os
import json
import time
from pathlib import Path
from dotenv import load_dotenv
from pydantic import BaseModel
from google import genai
from google.genai.errors import ServerError, ClientError

# تحميل مفتاح الـ API من ملف .env
load_dotenv(Path(__file__).resolve().parent / ".env")


class ConceptGroup(BaseModel):
    concept_name: str
    summary: str
    block_ids: list[int]


class ClassificationResult(BaseModel):
    concepts: list[ConceptGroup]


def _get_mock_result() -> dict:
    mock_response = ClassificationResult(
        concepts=[
            ConceptGroup(
                concept_name="Database Normalization",
                summary="Organizing tables to reduce data redundancy and improve integrity.",
                block_ids=[1, 2],
            ),
            ConceptGroup(
                concept_name="SQL Indexing",
                summary="Speeding up data retrieval operations on database tables.",
                block_ids=[3],
            ),
        ]
    )
    return mock_response.model_dump()


def classify_blocks_into_concepts(blocks: list[dict], use_mock: bool = False) -> dict:
    if use_mock:
        return _get_mock_result()

    client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))

    prompt = (
        "Group the following text blocks into clear concepts. "
        "For each concept, provide a concept_name, a short summary, and the matching block_ids.\n\n"
        f"Blocks:\n{json.dumps(blocks, ensure_ascii=False)}"
    )

    for attempt in range(3):
        try:
            response = client.models.generate_content(
                model="gemini-3.8-flash",
                contents=prompt,
                config={
                    "response_mime_type": "application/json",
                    "response_json_schema": ClassificationResult.model_json_schema(),
                },
            )
            return json.loads(response.text)

        except ServerError:
            print(f"Server busy (503). Attempt {attempt + 1}/3...")
            time.sleep(5)

        except ClientError as e:
            print(f"API Quota/Client error ({e.code}). Falling back to mock data...")
            break

    return _get_mock_result()


if __name__ == "__main__":
    sample_blocks = [
        {"id": 1, "text": "Normalization reduces data redundancy in relational databases."},
        {"id": 2, "text": "Third Normal Form (3NF) removes transitive dependencies."},
        {"id": 3, "text": "Indexes improve SELECT query performance on large tables."},
    ]

    result = classify_blocks_into_concepts(sample_blocks, use_mock=False)
    print(json.dumps(result, indent=2))
    