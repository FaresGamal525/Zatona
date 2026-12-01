
import os
import time
from pathlib import Path
from dotenv import load_dotenv
from google import genai
from google.genai.errors import ServerError
from pydantic import BaseModel

class Concept(BaseModel):
    concept_name: str
    summary: str

load_dotenv(Path(__file__).resolve().parent / ".env")

client = genai.Client(
    api_key=os.getenv("GEMINI_API_KEY")
)

for attempt in range(3):
    try:
        response = client.models.generate_content(
            model="gemini-3.8-flash",
            contents="Name the main concept: Normalization reduces data redundancy.",
            config={
                "response_mime_type": "application/json",
                "response_json_schema": Concept.model_json_schema(),
            },
        )

        print(response.text)
        break

    except ServerError:
        print(f"Server busy. Attempt {attempt + 1}/3")
        time.sleep(5)
