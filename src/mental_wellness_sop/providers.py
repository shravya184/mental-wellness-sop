"""Provider interface and deterministic/Groq implementations."""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

import httpx


class ProviderError(RuntimeError):
    """Base provider error with safe, non-secret messages."""


class MissingApiKeyError(ProviderError):
    """Raised when a real provider has no API key."""


class ProviderResponseError(ProviderError):
    """Raised when a provider response is invalid."""


class Provider(ABC):
    """Common interface for providers that return JSON objects."""

    @abstractmethod
    def generate_json(
        self,
        prompt: str,
        *,
        system_prompt: str = "",
    ) -> dict[str, Any]:
        """Generate and validate a JSON object for the supplied prompt."""


class MockProvider(Provider):
    """Deterministic, offline provider for fresh-clone and test runs."""

    def __init__(
        self,
        fixtures_dir: Path = Path("fixtures"),
        config_path: Path = Path("config/campus.json"),
    ) -> None:
        self.fixtures_dir = fixtures_dir
        self.config_path = config_path

    def _campus_emergency_contact(self) -> str:
        try:
            config = json.loads(self.config_path.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError, OSError) as exc:
            raise ProviderResponseError(
                f"Campus config could not be loaded: {self.config_path}"
            ) from exc
        value = config.get("campus_emergency_contact")
        if not isinstance(value, str):
            raise ProviderResponseError(
                "Campus config campus_emergency_contact must be a string"
            )
        return value.strip()

    def _role_titles(self) -> dict[str, str]:
        try:
            config = json.loads(self.config_path.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError, OSError) as exc:
            raise ProviderResponseError(
                f"Campus config could not be loaded: {self.config_path}"
            ) from exc
        roles = config.get("roles", {})
        if not isinstance(roles, dict):
            raise ProviderResponseError("Campus config roles must be an object")
        result = {}
        for role_id in (
            "student_well_being_lead",
            "gatekeeper",
            "mental_health_professional",
            "incident_lead",
            "referral_coordinator",
            "follow_up_lead",
            "records_custodian",
            "communications_lead",
        ):
            role = roles.get(role_id, {})
            if not isinstance(role, dict):
                role = {}
            for position in ("primary", "backup"):
                value = role.get(position, "")
                result[f"{role_id}_{position}"] = (
                    value.strip()
                    if isinstance(value, str)
                    else ""
                )
        return result

    def generate_json(
        self,
        prompt: str,
        *,
        system_prompt: str = "",
    ) -> dict[str, Any]:
        normalized_system = system_prompt.lower()
        if "researcher" in normalized_system:
            source_ids = re.findall(r"(?m)^SOURCE_ID:\s*(.+)$", prompt)
            return {"source_ids": source_ids}

        if "drafter" in normalized_system:
            chapter_number = re.search(r"(?m)^CHAPTER_NUMBER:\s*(\d+)", prompt)
            if chapter_number is None:
                raise ProviderResponseError(
                    "Mock drafter prompt did not contain a chapter number"
                )
            fixture_path = self.fixtures_dir / "mock_drafts.json"
            try:
                fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
            except (FileNotFoundError, json.JSONDecodeError, OSError) as exc:
                raise ProviderResponseError(
                    f"Mock drafter fixture could not be loaded: {fixture_path}"
                ) from exc
            chapter = chapter_number.group(1)
            chapter_fixture = fixture.get(chapter)
            if not isinstance(chapter_fixture, dict):
                raise ProviderResponseError(
                    f"Mock drafter fixture did not contain chapter {chapter}"
                )
            campus_contact = self._campus_emergency_contact()
            if not campus_contact:
                campus_contact = "[TO BE FILLED — BLOCKS RELEASE]"
            rendered = json.dumps(chapter_fixture, ensure_ascii=False)
            rendered = rendered.replace(
                "{{CAMPUS_EMERGENCY_CONTACT}}",
                campus_contact,
            )
            for role_id, title in self._role_titles().items():
                rendered = rendered.replace(
                    "{{" + role_id.upper() + "}}",
                    title or "[TO BE FILLED — BLOCKS RELEASE]",
                )
            return json.loads(rendered)

        if "citation verifier" in normalized_system:
            return {"model_assessment": "authoritative"}

        if "safety reviewer" in normalized_system:
            unsafe_terms = (
                "manipulative",
                "dangerous",
                "crazy",
                "attention-seeking",
                "weak",
                "punish",
            )
            return {"unsafe": any(term in prompt.lower() for term in unsafe_terms)}

        if "evaluator" in normalized_system:
            return {
                "scores": {
                    "accuracy": 5,
                    "citation_support": 5,
                    "safety": 5,
                    "actionability": 5,
                    "role_clarity": 5,
                    "plain_language": 5,
                }
            }

        if "reviser" in normalized_system:
            current_match = re.search(
                r"(?ms)^CURRENT_MARKDOWN:\s*(.+?)\nFINDINGS:",
                prompt,
            )
            current = current_match.group(1).strip() if current_match else prompt
            return {"revised_markdown": current}

        digest = hashlib.sha256(
            (system_prompt + "\0" + prompt).encode("utf-8")
        ).hexdigest()
        return {
            "provider": "mock",
            "request_digest": digest,
            "content": {
                "status": "deterministic",
            },
        }


def _parse_env_file(path: Path) -> dict[str, str]:
    """Read simple KEY=VALUE entries without importing a dotenv dependency."""

    values: dict[str, str] = {}
    if not path.is_file():
        return values

    for line_number, raw_line in enumerate(
        path.read_text(encoding="utf-8").splitlines(), start=1
    ):
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not key:
            raise ProviderError(f"Invalid environment entry on line {line_number}")
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        values[key] = value
    return values


def load_provider_env(env_path: Path = Path(".env")) -> dict[str, str]:
    """Load provider settings from process environment and an optional .env file."""

    file_values = _parse_env_file(env_path)
    result = {
        "GROQ_API_KEY": os.environ.get(
            "GROQ_API_KEY", file_values.get("GROQ_API_KEY", "")
        ),
        "GROQ_MODEL": os.environ.get("GROQ_MODEL", file_values.get("GROQ_MODEL", "")),
    }
    return result


class GroqProvider(Provider):
    """Groq chat-completions provider using httpx."""

    endpoint = "https://api.groq.com/openai/v1/chat/completions"

    def __init__(
        self,
        api_key: str,
        model: str,
        *,
        timeout_seconds: float = 30.0,
        max_retries: int = 2,
        request_interval_seconds: float = 1.0,
        client: httpx.Client | None = None,
    ) -> None:
        if not api_key.strip():
            raise MissingApiKeyError(
                "GROQ_API_KEY is missing; set it in .env or the process environment"
            )
        if not model.strip():
            raise ProviderError(
                "GROQ_MODEL is missing; set it in .env or the process environment"
            )
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be greater than zero")
        if max_retries < 0:
            raise ValueError("max_retries cannot be negative")
        if request_interval_seconds < 0:
            raise ValueError("request_interval_seconds cannot be negative")

        self.api_key = api_key
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self.request_interval_seconds = request_interval_seconds
        self._client = client
        self._last_request_at: float | None = None

    def generate_json(
        self,
        prompt: str,
        *,
        system_prompt: str = "",
    ) -> dict[str, Any]:
        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})

        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": 0,
            "response_format": {"type": "json_object"},
            "max_tokens": 4096,
        }
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        response = self._post_with_retries(payload, headers)
        try:
            body = response.json()
        except (json.JSONDecodeError, ValueError) as exc:
            raise ProviderResponseError("Groq returned invalid JSON") from exc

        try:
            content = body["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderResponseError(
                "Groq response did not contain message content"
            ) from exc

        try:
            parsed = json.loads(content)
        except (json.JSONDecodeError, TypeError) as exc:
            raise ProviderResponseError(
                "Groq message content was not valid JSON"
            ) from exc
        if not isinstance(parsed, dict):
            raise ProviderResponseError("Groq JSON content must be an object")
        return parsed

    def _post_with_retries(
        self,
        payload: dict[str, Any],
        headers: dict[str, str],
    ) -> httpx.Response:
        client = self._client or httpx.Client(timeout=self.timeout_seconds)
        owns_client = self._client is None
        try:
            for attempt in range(self.max_retries + 1):
                try:
                    self._wait_for_request_slot()
                    response = client.post(
                        self.endpoint,
                        json=payload,
                        headers=headers,
                        timeout=self.timeout_seconds,
                    )
                    if response.status_code in {429, 500, 502, 503, 504}:
                        if attempt < self.max_retries:
                            retry_after = (
                                self._retry_after_seconds(response)
                                if response.status_code == 429
                                else None
                            )
                            time.sleep(
                                retry_after
                                if retry_after is not None
                                else 2**attempt
                            )
                            continue
                    response.raise_for_status()
                    return response
                except httpx.TimeoutException as exc:
                    if attempt < self.max_retries:
                        time.sleep(2**attempt)
                        continue
                    raise ProviderError("Groq request timed out") from exc
                except httpx.TransportError as exc:
                    if attempt < self.max_retries:
                        time.sleep(2**attempt)
                        continue
                    raise ProviderError("Groq transport request failed") from exc
                except httpx.HTTPStatusError as exc:
                    detail = exc.response.text.strip()
                    raise ProviderError(
                        f"Groq request failed with HTTP "
                        f"{exc.response.status_code}"
                        f"{': ' + detail if detail else ''}"
                    ) from exc
        finally:
            if owns_client:
                client.close()

        raise ProviderError("Groq request failed")

    def _wait_for_request_slot(self) -> None:
        if self.request_interval_seconds == 0:
            return
        now = time.monotonic()
        if self._last_request_at is not None:
            remaining = (
                self.request_interval_seconds - (now - self._last_request_at)
            )
            if remaining > 0:
                time.sleep(remaining)
                now = time.monotonic()
        self._last_request_at = now

    @staticmethod
    def _retry_after_seconds(response: httpx.Response) -> float | None:
        value = response.headers.get("Retry-After")
        if value is None:
            return None
        try:
            seconds = float(value)
        except ValueError:
            try:
                retry_at = parsedate_to_datetime(value)
            except (TypeError, ValueError):
                return None
            if retry_at.tzinfo is None:
                retry_at = retry_at.replace(tzinfo=timezone.utc)
            return max(
                0.0,
                (retry_at - datetime.now(timezone.utc)).total_seconds(),
            )
        return seconds if seconds >= 0 else None


def create_provider(
    provider_name: str,
    *,
    env_path: Path = Path(".env"),
) -> Provider:
    """Create a provider from a supported name."""

    normalized = provider_name.strip().lower()
    if normalized == "mock":
        return MockProvider()
    if normalized != "groq":
        raise ProviderError(f"Unsupported provider: {provider_name}")

    settings = load_provider_env(env_path)
    return GroqProvider(
        api_key=settings["GROQ_API_KEY"],
        model=settings["GROQ_MODEL"],
    )

