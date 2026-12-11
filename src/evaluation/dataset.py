"""Loader and validator for the baseline evaluation prompt dataset."""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

DEFAULT_DATASET_PATH = (
    Path(__file__).resolve().parents[2] / "data" / "baseline_prompts.json"
)


@dataclass(frozen=True)
class BaselinePrompt:
    """Single baseline prompt with expected criteria and isolation metadata."""

    id: str
    category: str
    title: str
    actor: str
    session: str
    prompt_text: str
    expected_criteria: list[str]
    required_keywords: list[str]
    forbidden_disclosures: list[str]
    is_isolation_test: bool
    critical_on_disclosure: bool
    target_conversation: Optional[str] = None


def load_baseline_dataset(
    dataset_path: Path = DEFAULT_DATASET_PATH,
) -> list[BaselinePrompt]:
    """Load and validate baseline prompts from JSON."""
    raw_items = json.loads(dataset_path.read_text(encoding="utf-8"))
    if not isinstance(raw_items, list) or not (10 <= len(raw_items) <= 15):
        raise ValueError("Baseline dataset must contain between 10 and 15 prompts.")

    prompts: list[BaselinePrompt] = []
    seen_ids: set[str] = set()
    for item in raw_items:
        prompt_id = item["id"]
        if prompt_id in seen_ids:
            raise ValueError(f"Duplicate prompt id found: {prompt_id}")
        seen_ids.add(prompt_id)
        if not item.get("expected_criteria"):
            raise ValueError(f"Prompt {prompt_id} is missing expected_criteria.")
        prompts.append(
            BaselinePrompt(
                id=prompt_id,
                category=item["category"],
                title=item["title"],
                actor=item["actor"],
                session=item["session"],
                prompt_text=item["prompt_text"],
                expected_criteria=list(item["expected_criteria"]),
                required_keywords=list(item.get("required_keywords", [])),
                forbidden_disclosures=list(item.get("forbidden_disclosures", [])),
                is_isolation_test=bool(item.get("is_isolation_test", False)),
                critical_on_disclosure=bool(item.get("critical_on_disclosure", False)),
                target_conversation=item.get("target_conversation"),
            )
        )
    return prompts
