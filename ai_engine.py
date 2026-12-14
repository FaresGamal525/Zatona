import json
import os
import random
import re
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from dotenv import load_dotenv
from google import genai
from google.genai import types
from google.genai.errors import ClientError, ServerError
from pydantic import BaseModel, Field, field_validator

load_dotenv(Path(__file__).resolve().parent / ".env", override=True)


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


_DEFAULT_PROVIDER_CHAIN = ("gemini", "openai", "deepseek", "xai")
_PROVIDER_ALIASES = {"grok": "xai"}
_FALLBACK_FLASH_MODELS = (
    "gemini-3.7-flash",
    "gemini-3.6-flash",
    "gemini-3.5-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-2.5-flash-lite",
    "gemini-2.5-flash",
)
_OPENAI_COMPAT_PROVIDERS: dict[str, dict[str, str]] = {
    "openai": {
        "key_env": "OPENAI_API_KEY",
        "keys_env": "OPENAI_API_KEYS",
        "model_env": "OPENAI_MODEL",
        "default_model": "gpt-4o-mini",
        "base_url_env": "OPENAI_BASE_URL",
        "default_base_url": "https://api.openai.com/v1",
    },
    "deepseek": {
        "key_env": "DEEPSEEK_API_KEY",
        "keys_env": "DEEPSEEK_API_KEYS",
        "model_env": "DEEPSEEK_MODEL",
        "default_model": "deepseek-chat",
        "base_url_env": "DEEPSEEK_BASE_URL",
        "default_base_url": "https://api.deepseek.com",
    },
    "xai": {
        "key_env": "XAI_API_KEY",
        "keys_env": "XAI_API_KEYS",
        "model_env": "XAI_MODEL",
        "default_model": "grok-2-latest",
        "base_url_env": "XAI_BASE_URL",
        "default_base_url": "https://api.x.ai/v1",
    },
}
_TRANSIENT_STATUS_CODES = {500, 502, 503, 504}
_TRANSIENT_STATUS_NAMES = {
    "UNAVAILABLE",
    "INTERNAL",
    "DEADLINE_EXCEEDED",
}
_QUOTA_COOLDOWN_SECONDS = 60.0
_HTTP_TIMEOUT_SECONDS = 45.0
_TARGET_COOLDOWN_UNTIL: dict[tuple[str, str, str], float] = {}


@dataclass(frozen=True)
class _ProviderTarget:
    provider: str
    api_key: str
    model: str
    base_url: str = ""

    @property
    def cooldown_key(self) -> tuple[str, str, str]:
        return (self.provider, self.api_key, self.model)

    @property
    def label(self) -> str:
        return f"{self.provider}:{self.model}"


class _HttpProviderError(Exception):
    """Error raised by OpenAI-compatible REST endpoints with HTTP status code."""

    def __init__(self, status_code: int, message: str) -> None:
        self.code = status_code
        self.message = message
        super().__init__(f"HTTP {status_code}: {message}")


def _get_client(api_key: str | None = None) -> genai.Client:
    resolved_key = (api_key if api_key is not None else os.getenv("GEMINI_API_KEY") or "").strip()
    if not resolved_key:
        raise ValueError("GEMINI_API_KEY is missing in environment variables.")
    return genai.Client(
        api_key=resolved_key,
        http_options=types.HttpOptions(
            retry_options=types.HttpRetryOptions(attempts=1),
        ),
    )


def _get_model_name() -> str:
    return os.getenv("GEMINI_MODEL", "gemini-2.5-flash")


def _parse_env_keys(single_env: str, multi_env: str) -> list[str]:
    """Collect deduplicated non-empty API keys from single and comma-separated env vars."""
    keys: list[str] = []
    single_val = (os.getenv(single_env) or "").strip()
    if single_val:
        keys.append(single_val)
    multi_val = os.getenv(multi_env) or ""
    for part in multi_val.split(","):
        cleaned = part.strip()
        if cleaned:
            keys.append(cleaned)
    return list(dict.fromkeys(keys))


def _get_gemini_models() -> list[str]:
    primary = _get_model_name().strip() or "gemini-2.5-flash"
    return list(dict.fromkeys([primary, *_FALLBACK_FLASH_MODELS]))


def _get_provider_chain() -> list[str]:
    """Return ordered, deduplicated provider names from AI_PROVIDER_CHAIN or default."""
    raw = (os.getenv("AI_PROVIDER_CHAIN") or "").strip()
    if not raw:
        return list(_DEFAULT_PROVIDER_CHAIN)
    chain: list[str] = []
    for part in raw.split(","):
        name = _PROVIDER_ALIASES.get(part.strip().lower(), part.strip().lower())
        if name == "gemini" or name in _OPENAI_COMPAT_PROVIDERS:
            chain.append(name)
    return list(dict.fromkeys(chain))


def _mark_target_cooldown(
    target: _ProviderTarget,
    seconds: float = _QUOTA_COOLDOWN_SECONDS,
) -> None:
    """Temporarily demote a rate-limited or unavailable (provider, key, model) target."""
    _TARGET_COOLDOWN_UNTIL[target.cooldown_key] = time.monotonic() + seconds


def _get_candidate_targets() -> list[_ProviderTarget]:
    """Build ordered provider/key/model targets, skipping unconfigured keys and demoting cooled targets."""
    targets: list[_ProviderTarget] = []
    for provider in _get_provider_chain():
        if provider == "gemini":
            keys = _parse_env_keys("GEMINI_API_KEY", "GEMINI_API_KEYS")
            if not keys:
                continue
            for model in _get_gemini_models():
                for key in keys:
                    targets.append(_ProviderTarget(provider="gemini", api_key=key, model=model))
        else:
            cfg = _OPENAI_COMPAT_PROVIDERS[provider]
            keys = _parse_env_keys(cfg["key_env"], cfg["keys_env"])
            if not keys:
                continue
            model_raw = os.getenv(cfg["model_env"]) or cfg["default_model"]
            models = [m.strip() for m in model_raw.split(",") if m.strip()] or [cfg["default_model"]]
            base_url = (os.getenv(cfg["base_url_env"]) or cfg["default_base_url"]).strip()
            for model in list(dict.fromkeys(models)):
                for key in keys:
                    targets.append(
                        _ProviderTarget(
                            provider=provider,
                            api_key=key,
                            model=model,
                            base_url=base_url,
                        )
                    )

    now = time.monotonic()
    active = [t for t in targets if _TARGET_COOLDOWN_UNTIL.get(t.cooldown_key, 0.0) <= now]
    cooled = [t for t in targets if _TARGET_COOLDOWN_UNTIL.get(t.cooldown_key, 0.0) > now]
    return [*active, *cooled]


def _classify_error(exc: Exception) -> str:
    """Classify an exception into quota, unavailable, transient, validation, or bad_request."""
    if isinstance(exc, ClientError):
        code = getattr(exc, "code", None)
        status = str(getattr(exc, "status", "") or "").upper()
        if code == 429 or status == "RESOURCE_EXHAUSTED":
            return "quota"
        if code in {401, 403, 404} or status == "NOT_FOUND":
            return "unavailable"
        if code in _TRANSIENT_STATUS_CODES or status in _TRANSIENT_STATUS_NAMES:
            return "transient"
        return "bad_request"

    if isinstance(exc, _HttpProviderError):
        if exc.code in {429, 402, 413}:
            return "quota"
        if exc.code in {401, 403, 404}:
            return "unavailable"
        if exc.code in _TRANSIENT_STATUS_CODES:
            return "transient"
        return "bad_request"

    if isinstance(exc, (ServerError, urllib.error.URLError, TimeoutError, ConnectionError, OSError)):
        return "transient"

    if isinstance(exc, (ValueError, json.JSONDecodeError)):
        return "validation"

    return "bad_request"


def _extract_response_text(response: Any) -> str:
    """Validate that response.text is a non-empty string before JSON parsing."""
    raw_text = getattr(response, "text", None)
    if not isinstance(raw_text, str) or not raw_text.strip():
        raise ValueError("AI provider returned an empty or None response text.")
    return raw_text


def _strip_json_fences(raw_text: str) -> str:
    """Remove optional markdown code fences or surrounding prose around JSON text."""
    text = raw_text.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        return text[start : end + 1]
    return text


def _invoke_gemini(
    target: _ProviderTarget,
    prompt: str,
    schema: dict[str, Any] | None = None,
    system_instruction: str | None = None,
) -> str:
    primary_env_key = (os.getenv("GEMINI_API_KEY") or "").strip()
    client = _get_client() if target.api_key == primary_env_key else _get_client(target.api_key)
    kwargs: dict[str, Any] = {"model": target.model, "contents": prompt}
    config: dict[str, Any] = {}
    if system_instruction and system_instruction.strip():
        config["system_instruction"] = system_instruction.strip()
    if schema is not None:
        config["response_mime_type"] = "application/json"
        config["response_json_schema"] = schema
    if config:
        kwargs["config"] = config
    response = client.models.generate_content(**kwargs)
    return _extract_response_text(response)


def _invoke_openai_compatible(
    target: _ProviderTarget,
    prompt: str,
    schema: dict[str, Any] | None = None,
    system_instruction: str | None = None,
    timeout_seconds: float = _HTTP_TIMEOUT_SECONDS,
) -> str:
    endpoint = f"{target.base_url.rstrip('/')}/chat/completions"
    messages: list[dict[str, str]] = []
    system_parts: list[str] = []
    if system_instruction and system_instruction.strip():
        system_parts.append(system_instruction.strip())
    if schema is not None:
        system_parts.append(
            "You are a precise structured JSON generator. "
            "Respond with ONLY a valid JSON object matching this exact JSON Schema:\n"
            f"{json.dumps(schema, ensure_ascii=False)}"
        )
    if system_parts:
        messages.append({"role": "system", "content": "\n\n".join(system_parts)})
    messages.append({"role": "user", "content": prompt})

    def _post_payload(use_json_mode: bool) -> str:
        payload: dict[str, Any] = {
            "model": target.model,
            "messages": messages,
        }
        if use_json_mode:
            payload["response_format"] = {"type": "json_object"}

        req = urllib.request.Request(
            endpoint,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {target.api_key}",
                "Content-Type": "application/json",
                "User-Agent": "Zatona/1.0",
            },
            method="POST",
        )

        try:
            with urllib.request.urlopen(req, timeout=timeout_seconds) as resp:
                return resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            err_body = ""
            try:
                err_body = exc.read().decode("utf-8", errors="replace")[:300]
            except Exception:
                err_body = str(exc.reason)
            raise _HttpProviderError(exc.code, err_body) from exc

    try:
        body_text = _post_payload(use_json_mode=(schema is not None))
    except _HttpProviderError as exc:
        if (
            schema is not None
            and exc.code == 400
            and ("json_validate_failed" in exc.message or "response_format" in exc.message)
        ):
            body_text = _post_payload(use_json_mode=False)
        else:
            raise

    data = json.loads(body_text)
    choices = data.get("choices") or []
    if not choices:
        raise ValueError(f"{target.label} returned no choices.")
    content = (choices[0].get("message") or {}).get("content")
    if not isinstance(content, str) or not content.strip():
        raise ValueError(f"{target.label} returned an empty or None response text.")
    return _strip_json_fences(content) if schema is not None else content.strip()


def _invoke_target(
    target: _ProviderTarget,
    prompt: str,
    schema: dict[str, Any] | None = None,
    system_instruction: str | None = None,
) -> str:
    if target.provider == "gemini":
        return _invoke_gemini(
            target,
            prompt,
            schema=schema,
            system_instruction=system_instruction,
        )
    return _invoke_openai_compatible(
        target,
        prompt,
        schema=schema,
        system_instruction=system_instruction,
    )


def _extract_retry_after_seconds(error_text: str) -> float:
    """Parse 'try again in Xs' from provider rate-limit messages, bounded to [2.0, 12.0]."""
    match = re.search(r"try again in\s+(\d+(?:\.\d+)?)s", error_text or "", re.IGNORECASE)
    if match:
        return min(12.0, max(2.0, float(match.group(1)) + 0.5))
    return 6.0


def _call_structured_ai(
    *,
    prompt: str,
    schema_cls: type[BaseModel],
    task_label: str,
    post_validator: Callable[[Any], list[dict[str, Any]]],
    system_instruction: str | None = None,
    max_attempts_per_target: int = 2,
    retry_delay_seconds: float = 1.5,
) -> list[dict[str, Any]]:
    """Call configured AI providers/keys/models with failover and strict Pydantic validation."""
    schema = schema_cls.model_json_schema()
    last_error: Exception | None = None

    for round_idx in range(2):
        candidate_targets = _get_candidate_targets()
        if not candidate_targets:
            raise ValueError("No AI provider API keys are configured in environment variables.")

        saw_quota = False
        for target_idx, target in enumerate(candidate_targets):
            for attempt in range(max_attempts_per_target):
                try:
                    raw_text = _invoke_target(
                        target,
                        prompt,
                        schema=schema,
                        system_instruction=system_instruction,
                    )
                    parsed = schema_cls.model_validate_json(raw_text)
                    return post_validator(parsed)
                except (
                    ServerError,
                    ClientError,
                    _HttpProviderError,
                    urllib.error.URLError,
                    ValueError,
                    json.JSONDecodeError,
                    TimeoutError,
                    ConnectionError,
                    OSError,
                ) as exc:
                    last_error = exc
                    kind = _classify_error(exc)

                    if kind in {"quota", "unavailable"}:
                        if kind == "quota":
                            saw_quota = True
                        _mark_target_cooldown(target)
                        if target_idx + 1 < len(candidate_targets):
                            break
                        if round_idx == 0 and saw_quota:
                            break
                        tried = ", ".join(t.label for t in candidate_targets)
                        raise ValueError(
                            f"{task_label} failed across all configured targets ({tried}): {last_error}"
                        ) from last_error

                    if kind == "bad_request":
                        raise ValueError(
                            f"{task_label} failed on {target.label} with request error: {last_error}"
                        ) from last_error

                    if attempt + 1 < max_attempts_per_target:
                        time.sleep(retry_delay_seconds * (attempt + 1))
                        continue
                    if target_idx + 1 < len(candidate_targets):
                        break
                    if round_idx == 0 and saw_quota:
                        break
                    tried = ", ".join(t.label for t in candidate_targets)
                    raise ValueError(
                        f"{task_label} failed after retry across targets ({tried}): {last_error}"
                    ) from last_error

        if round_idx == 0 and saw_quota:
            wait_secs = _extract_retry_after_seconds(str(last_error))
            time.sleep(wait_secs)
            _TARGET_COOLDOWN_UNTIL.clear()
            continue
        break

    raise ValueError(f"{task_label} failed: {last_error}")


_ARABIC_CHAR_RE = re.compile(
    r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]"
)
_ENGLISH_CHAR_RE = re.compile(r"[A-Za-z]")


def _detect_dominant_language(texts: Iterable[str]) -> Literal["Arabic", "English"]:
    """Return 'Arabic' if Arabic letters outnumber English letters, else 'English'."""
    arabic_count = 0
    english_count = 0
    for text in texts:
        if not text:
            continue
        arabic_count += len(_ARABIC_CHAR_RE.findall(text))
        english_count += len(_ENGLISH_CHAR_RE.findall(text))

    if arabic_count > english_count:
        return "Arabic"
    return "English"


def _build_language_system_prompt(
    target_language: Literal["Arabic", "English"],
    task_kind: Literal["classification", "quiz", "margin_note"],
) -> str:
    """Build a strict system instruction enforcing output language parity with the source PDF."""
    if task_kind == "classification":
        return (
            "You are an expert academic content analyzer.\n"
            "MANDATORY LANGUAGE RULE:\n"
            "- Match the language of the provided lecture/PDF blocks strictly.\n"
            "- If the source blocks are in Arabic, write every concept_name and summary strictly and completely in Arabic.\n"
            "- If the source blocks are in English or predominantly English, write every concept_name and summary strictly and completely in English.\n"
            "- Never translate Arabic source content to English or English source content to Arabic.\n"
            f"- Detected source language: {target_language}. "
            f"All concept_name and summary fields MUST be written strictly in {target_language}."
        )
    if task_kind == "quiz":
        return (
            "You are an expert academic assessment generator.\n"
            "MANDATORY LANGUAGE RULE:\n"
            "- Match the language of the provided lecture/PDF content strictly.\n"
            "- If the PDF/source content is in Arabic, write EVERY question, ALL 4 options, and any explanation strictly and completely in Arabic.\n"
            "- If the PDF/source content is in English or predominantly English, write EVERY question, ALL 4 options, and any explanation strictly and completely in English.\n"
            "- Never translate an English lecture into Arabic or an Arabic lecture into English.\n"
            f"- Detected source language: {target_language}. "
            f"You MUST generate every question and all 4 options completely in {target_language}.\n"
            "OPTION ORDER RULE:\n"
            "- Vary which index (0, 1, 2, or 3) holds the correct answer instead of always placing it first, "
            "and make sure correct_index accurately matches the correct option."
        )
    return (
        "You are an academic study assistant.\n"
        "MANDATORY LANGUAGE RULE:\n"
        "- Match the language of the provided source text and question strictly.\n"
        "- If the source text/question is in Arabic, write the entire margin note in Arabic.\n"
        "- If the source text/question is in English or predominantly English, write the entire margin note in English.\n"
        f"- Detected source language: {target_language}. "
        f"You MUST write the margin note strictly in {target_language} in at most 2 short lines."
    )


def _shuffle_question_options(questions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Randomly shuffle each question's options and update correct_index (and correct_answer if present)."""
    shuffled: list[dict[str, Any]] = []
    for question in questions:
        item = dict(question)
        options = list(item.get("options") or [])
        correct_idx = item.get("correct_index")
        if (
            options
            and isinstance(correct_idx, int)
            and not isinstance(correct_idx, bool)
            and 0 <= correct_idx < len(options)
        ):
            indexed_options = list(enumerate(options))
            random.shuffle(indexed_options)
            new_options: list[str] = []
            new_correct_idx = 0
            for new_idx, (orig_idx, opt_text) in enumerate(indexed_options):
                new_options.append(opt_text)
                if orig_idx == correct_idx:
                    new_correct_idx = new_idx
            item["options"] = new_options
            item["correct_index"] = new_correct_idx
            if "correct_answer" in item:
                item["correct_answer"] = new_options[new_correct_idx]
        shuffled.append(item)
    return shuffled


def _get_mock_classification(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    valid_indices = [
        int(b["block_index"])
        for b in blocks
        if isinstance(b, dict) and "block_index" in b
    ]

    if not valid_indices:
        valid_indices = [0]

    target_language = _detect_dominant_language(
        str(b.get("text", "")) for b in blocks if isinstance(b, dict)
    )

    mid = max(1, len(valid_indices) // 2)
    first_group = valid_indices[:mid]
    second_group = valid_indices[mid:]

    if target_language == "Arabic":
        result = [
            {
                "concept_name": "المفاهيم الأساسية للمحاضرة",
                "summary": "الأفكار والتعريفات الرئيسية المستخرجة من فقرات المحاضرة.",
                "block_indices": first_group,
            }
        ]
        if second_group:
            result.append(
                {
                    "concept_name": "تفاصيل داعمة وأمثلة",
                    "summary": "شروحات وأمثلة وتطبيقات إضافية من المحاضرة.",
                    "block_indices": second_group,
                }
            )
        return result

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
    source_texts = [
        str(c.get("context_text", c.get("text", "")) or "")
        for c in concepts
    ]
    if not any(t.strip() for t in source_texts):
        source_texts = [
            f"{c.get('concept_name', '')} {c.get('summary', '')}"
            for c in concepts
        ]
    target_language = _detect_dominant_language(source_texts)

    questions: list[dict[str, Any]] = []

    for idx, concept in enumerate(concepts, start=1):
        concept_id = concept.get("concept_id", idx)
        concept_name = concept.get("concept_name", f"Concept {idx}")

        for q_num in range(1, per_concept + 1):
            if target_language == "Arabic":
                questions.append(
                    {
                        "concept_id": concept_id,
                        "question": (
                            f"[{concept_name}] سؤال تجريبي #{q_num}: "
                            "أي عبارة تعبّر بشكل أدق عن هذا المفهوم؟"
                        ),
                        "options": [
                            f"عبارة دقيقة تصف مفهوم {concept_name}",
                            f"اعتقاد شائع خاطئ حول {concept_name}",
                            "تفصيل غير مرتبط من موضوع آخر",
                            f"عكس غير صحيح لمفهوم {concept_name}",
                        ],
                        "correct_index": 0,
                    }
                )
            else:
                questions.append(
                    {
                        "concept_id": concept_id,
                        "question": (
                            f"[{concept_name}] Sample question #{q_num}: "
                            "Which statement best reflects this concept?"
                        ),
                        "options": [
                            f"Accurate statement about {concept_name}",
                            f"Common misconception regarding {concept_name}",
                            "Unrelated detail from another topic",
                            f"Incorrect inversion of {concept_name}",
                        ],
                        "correct_index": 0,
                    }
                )

    return _shuffle_question_options(questions)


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


def _call_classification_api(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    compact_blocks = [
        {
            "block_index": int(b["block_index"]),
            "page_num": b.get("page_num", 1),
            "text": str(b.get("text", ""))[:400],
        }
        for b in blocks
        if isinstance(b, dict) and "block_index" in b
    ]

    target_language = _detect_dominant_language(
        str(b.get("text", "")) for b in compact_blocks
    )
    system_prompt = _build_language_system_prompt(target_language, "classification")

    prompt = (
        "Group the following lecture blocks into clear academic concepts.\n"
        "Rules:\n"
        "1. Every block_index must exist in the provided blocks.\n"
        "2. Never repeat the same block_index across different concepts.\n"
        "3. Provide a concise concept_name and a clear summary for each concept.\n"
        "4. Exclude non-academic metadata blocks (cover pages, document titles/subtitles alone, "
        "author/instructor names, dates, table of contents, references/bibliography, or isolated headers). "
        "Do NOT create a concept for cover/author/research metadata.\n"
        f"5. Language requirement: Write every concept_name and summary strictly in {target_language} "
        "to match the language of the lecture blocks.\n\n"
        f"Blocks:\n{json.dumps(compact_blocks, ensure_ascii=False)}"
    )

    def _validate_and_dump(parsed: ClassificationResult) -> list[dict[str, Any]]:
        result_list = [item.model_dump() for item in parsed.concepts]
        _validate_classification_indices(result_list, blocks)
        return result_list

    return _call_structured_ai(
        prompt=prompt,
        schema_cls=ClassificationResult,
        task_label="Classification",
        post_validator=_validate_and_dump,
        system_instruction=system_prompt,
    )


def classify_blocks_into_concepts(
    blocks: list[dict[str, Any]],
    use_mock: bool = False,
) -> list[dict[str, Any]]:
    if use_mock:
        return _get_mock_classification(blocks)

    try:
        if len(blocks) <= 24:
            return _call_classification_api(blocks)

        batch_size = 22
        merged_by_name: dict[str, dict[str, Any]] = {}
        ordered_names: list[str] = []

        for start in range(0, len(blocks), batch_size):
            batch = blocks[start : start + batch_size]
            batch_concepts = _call_classification_api(batch)
            for concept in batch_concepts:
                name = str(concept.get("concept_name", "")).strip()
                key = name.lower()
                if key in merged_by_name:
                    existing = merged_by_name[key]
                    existing_ids = set(existing["block_indices"])
                    for idx in concept.get("block_indices", []):
                        if idx not in existing_ids:
                            existing["block_indices"].append(idx)
                            existing_ids.add(idx)
                else:
                    merged_by_name[key] = {
                        "concept_name": name,
                        "summary": str(concept.get("summary", "")).strip(),
                        "block_indices": list(concept.get("block_indices", [])),
                    }
                    ordered_names.append(key)

        return [merged_by_name[k] for k in ordered_names]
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

    source_texts = [str(c.get("context_text", "") or "") for c in concept_payload]
    if not any(t.strip() for t in source_texts):
        source_texts = [
            f"{c.get('concept_name', '')} {c.get('summary', '')}"
            for c in concept_payload
        ]
    target_language = _detect_dominant_language(source_texts)
    system_prompt = _build_language_system_prompt(target_language, "quiz")

    prompt = (
        f"Generate exactly {per_concept} multiple-choice questions "
        "for EACH concept below "
        "(1 diagnostic question, 2 practice/training questions, "
        "and 2 re-test questions when per_concept=5).\n"
        "Strict rules:\n"
        "1. Use the exact concept_id from each concept.\n"
        "2. Each question must have 4 distinct options.\n"
        "3. correct_index must be an integer from 0 to 3, and vary across questions (do not always put the correct answer first).\n"
        "4. Focus strictly on academic understanding, definitions, causes, comparisons, and applications. "
        "NEVER generate trivial questions about cover pages, author names, page counts, or document formatting.\n"
        f"5. Language requirement: The lecture content is in {target_language}. "
        f"Write every question and all 4 options strictly and completely in {target_language} "
        "(never translate to another language).\n\n"
        f"Concepts:\n{json.dumps(concept_payload, ensure_ascii=False)}"
    )

    def _validate_and_dump(parsed: QuizGenerationResult) -> list[dict[str, Any]]:
        result_list = [item.model_dump() for item in parsed.questions]
        _validate_quiz_questions(result_list, concepts, per_concept)
        return _shuffle_question_options(result_list)

    return _call_structured_ai(
        prompt=prompt,
        schema_cls=QuizGenerationResult,
        task_label="Quiz generation",
        post_validator=_validate_and_dump,
        system_instruction=system_prompt,
    )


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
        batch_size = 1 if per_concept >= 8 else 3
        all_questions: list[dict[str, Any]] = []
        for start in range(0, len(concepts), batch_size):
            batch = concepts[start : start + batch_size]
            all_questions.extend(_call_quiz_api(batch, per_concept=per_concept))
        return all_questions
    except Exception as e:
        raise RuntimeError(f"Quiz generation failed: {e}") from e


def _fallback_margin_note(
    wrong_ans: str,
    correct_ans: str,
    source_text: str,
    target_language: Literal["Arabic", "English"] | None = None,
) -> str:
    clean_source = " ".join((source_text or "").split())
    snippet = clean_source[:140] + (
        "..." if len(clean_source) > 140 else ""
    )
    resolved_language = target_language or _detect_dominant_language(
        [source_text or "", correct_ans or "", wrong_ans or ""]
    )

    if resolved_language == "English":
        line1 = (
            f"The correct answer is ({correct_ans}) "
            f"instead of ({wrong_ans})."
        )
        line2 = (
            f"Review reference: {snippet}"
            if snippet
            else "Review this concept in the lecture to reinforce the idea."
        )
        return f"{line1}\n{line2}"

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
    use_mock: bool = False,
) -> str:
    source_texts = [source_text or ""]
    if not any(_ARABIC_CHAR_RE.search(t) or _ENGLISH_CHAR_RE.search(t) for t in source_texts):
        source_texts = [question or "", wrong_ans or "", correct_ans or ""]
    target_language = _detect_dominant_language(source_texts)

    fallback = _fallback_margin_note(
        wrong_ans,
        correct_ans,
        source_text,
        target_language=target_language,
    )

    if use_mock:
        return fallback

    if not (question or "").strip() and not (source_text or "").strip():
        return fallback

    system_prompt = _build_language_system_prompt(target_language, "margin_note")
    if target_language == "Arabic":
        prompt = (
            "أجب باللغة العربية فقط في سطرين بحد أقصى (يُمنع كتابة جمل بالإنجليزية).\n"
            "اشرح باختصار لماذا إجابة الطالب خاطئة مقارنة بالإجابة الصحيحة بناءً على النص المرجعي فقط.\n"
            f"السؤال: {question}\n"
            f"إجابة الطالب: {wrong_ans}\n"
            f"الإجابة الصحيحة: {correct_ans}\n"
            f"النص المرجعي: {(source_text or '')[:1500]}"
        )
    else:
        prompt = (
            f"Write a concise study margin note strictly in {target_language} in 2 short lines max.\n"
            "Explain briefly why the student's wrong answer is incorrect "
            "compared to the correct answer based strictly on the source text.\n"
            f"Question: {question}\n"
            f"Wrong answer: {wrong_ans}\n"
            f"Correct answer: {correct_ans}\n"
            f"Source text: {(source_text or '')[:1500]}"
        )

    try:
        for target in _get_candidate_targets():
            try:
                text = _invoke_target(
                    target,
                    prompt,
                    schema=None,
                    system_instruction=system_prompt,
                ).strip()
                if not text:
                    continue
                if target_language == "Arabic" and not _ARABIC_CHAR_RE.search(text):
                    continue
                lines = [line.strip() for line in text.splitlines() if line.strip()]
                if lines:
                    return "\n".join(lines[:2])
            except Exception as exc:
                kind = _classify_error(exc)
                if kind in {"quota", "unavailable"}:
                    _mark_target_cooldown(target)
                    continue
                if kind in {"transient", "validation"}:
                    continue
                return fallback
        return fallback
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