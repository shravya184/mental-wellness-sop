"""Load and validate the stored source registry."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from .models import SourceRegistry, VerificationStatus


def load_registry(path: Path) -> SourceRegistry:
    """Load a registry YAML file and validate its complete schema."""

    if not path.is_file():
        raise FileNotFoundError(f"Source registry not found: {path}")

    try:
        raw: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ValueError(f"Invalid YAML in source registry: {path}") from exc

    if raw is None:
        raise ValueError(f"Source registry is empty: {path}")

    return SourceRegistry.model_validate(raw)


def registry_summary(registry: SourceRegistry) -> dict[str, int]:
    """Count entries by verification status."""

    counts = {
        VerificationStatus.VERIFIED.value: 0,
        VerificationStatus.UNVERIFIED.value: 0,
        VerificationStatus.BLOCKED.value: 0,
    }
    for entry in registry.entries:
        counts[entry.verification_status.value] += 1
    return counts

