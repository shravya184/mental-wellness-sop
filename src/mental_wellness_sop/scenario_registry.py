"""Load and validate synthetic scenario files."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from .models import SyntheticScenario


def load_scenarios(path: Path) -> list[SyntheticScenario]:
    """Load scenario YAML files from a directory."""

    if not path.is_dir():
        raise FileNotFoundError(f"Scenario directory not found: {path}")

    scenarios = []
    for scenario_path in sorted(path.glob("*.yaml")):
        try:
            raw: Any = yaml.safe_load(scenario_path.read_text(encoding="utf-8"))
        except yaml.YAMLError as exc:
            raise ValueError(
                f"Invalid YAML in scenario: {scenario_path}"
            ) from exc
        if raw is None:
            raise ValueError(f"Scenario is empty: {scenario_path}")
        scenarios.append(SyntheticScenario.model_validate(raw))

    ids = [scenario.scenario_id for scenario in scenarios]
    if len(ids) != len(set(ids)):
        raise ValueError("Scenario directory contains duplicate scenario_id values")
    return scenarios
