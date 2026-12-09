"""Convert result dataclasses to JSON-ready structures and write report files."""

from __future__ import annotations

import json
from dataclasses import fields, is_dataclass
from datetime import date
from enum import Enum
from pathlib import Path
from typing import Any

from pe_monitor.periods import Period


def to_jsonable(value: Any) -> Any:
    """Recursively convert dataclasses, periods, dates and enums to plain JSON types.

    Numbers are passed through at full precision: the JSON file is data for
    other tools, and rounding belongs to whoever presents it.
    """
    if isinstance(value, Period):
        return str(value)
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, date):
        return value.isoformat()
    if is_dataclass(value) and not isinstance(value, type):
        return {field.name: to_jsonable(getattr(value, field.name)) for field in fields(value)}
    if isinstance(value, dict):
        return {str(key): to_jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_jsonable(item) for item in value]
    return value


def write_reports(out_dir: Path, stem: str, markdown: str, data: Any) -> tuple[Path, Path]:
    """Write ``<stem>.md`` and ``<stem>.json`` into ``out_dir``, creating it if needed."""
    out_dir.mkdir(parents=True, exist_ok=True)
    markdown_path = out_dir / f"{stem}.md"
    json_path = out_dir / f"{stem}.json"
    markdown_path.write_text(markdown, encoding="utf-8")
    json_path.write_text(json.dumps(to_jsonable(data), indent=2) + "\n", encoding="utf-8")
    return markdown_path, json_path
