from typing import Literal
from pydantic import BaseModel, Field


class ConceptItem(BaseModel):
    concept_name: str
    difficulty: Literal["easy", "medium", "hard"]
    summary: str = Field(max_length=160)


class ExtractionResult(BaseModel):
    items: list[ConceptItem]


fake_api_response = """
{
  "items": [
    {
      "concept_name": "Normalization",
      "difficulty": "medium",
      "summary": "Reduces data redundancy by organizing tables cleanly."
    },
    {
      "concept_name": "Indexing",
      "difficulty": "easy",
      "summary": "Speeds up read queries at the cost of extra write and storage overhead."
    }
  ]
}
"""

parsed = ExtractionResult.model_validate_json(fake_api_response)
for item in parsed.items:
    print(f"- {item.concept_name} [{item.difficulty}]: {item.summary}")