from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml


@dataclass(slots=True)
class CompanionChecklist:
    data: dict[str, Any]

    def items_for(self, key: str) -> list[str]:
        section = self.data.get(key, {})
        if isinstance(section, dict):
            items = section.get("items", [])
            return [str(item) for item in items]
        if isinstance(section, list):
            return [str(item) for item in section]
        return []


def load_companion_checklists(path: str | Path) -> CompanionChecklist:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    return CompanionChecklist(data=data)
