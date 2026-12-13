"""Provider interface and deterministic/Groq implementations."""

from __future__ import annotations

import hashlib
import json
import os
import time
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

    def generate_json(
        self,
        prompt: str,
        *,
        system_prompt: str = "",
    ) -> dict[str, Any]:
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

        self.api_key = api_key
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self._client = client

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
                    response = client.post(
                        self.endpoint,
                        json=payload,
                        headers=headers,
                        timeout=self.timeout_seconds,
                    )
                    if response.status_code in {429, 500, 502, 503, 504}:
                        if attempt < self.max_retries:
                            time.sleep(2**attempt)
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
                    raise ProviderError(
                        f"Groq request failed with HTTP {exc.response.status_code}"
                    ) from exc
        finally:
            if owns_client:
                client.close()

        raise ProviderError("Groq request failed")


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

