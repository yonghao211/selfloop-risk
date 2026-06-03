# -*- coding: utf-8 -*-
"""Configuration loading for low-touch host-project integration."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List


VALID_SAFETY_MODES = {"auto_with_rollback", "dry_run", "manual_review"}


@dataclass
class EmbeddedConfig:
    """Configuration for embedding the optimizer into another project."""

    project_root: Path
    project_name: str = "host-project"
    runner_command: str = ""
    runner_timeout: int = 600
    cases_path: str = ""
    outputs_path: str = ""
    error_signals_path: str = ""
    traces_path: str = ""
    auto_discover: bool = True
    include: List[str] = field(default_factory=list)
    exclude: List[str] = field(default_factory=list)
    marked_artifacts: Dict[str, str] = field(default_factory=dict)
    safety_mode: str = "auto_with_rollback"
    min_evaluation_score: float = 0.0
    adapters_path: str = ""
    raw: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: Dict[str, Any], base_dir: str | Path | None = None) -> "EmbeddedConfig":
        base = Path(base_dir or ".").resolve()
        project = data.get("project", {}) or {}
        runner = data.get("runner", {}) or {}
        data_cfg = data.get("data", {}) or {}
        artifacts = data.get("artifacts", {}) or {}
        safety = data.get("safety", {}) or {}
        adapters = data.get("adapters", {}) or {}
        root_value = project.get("root", ".")
        project_root = Path(root_value)
        if not project_root.is_absolute():
            project_root = (base / project_root).resolve()
        return cls(
            project_root=project_root,
            project_name=str(project.get("name", "host-project")),
            runner_command=str(runner.get("command", "")),
            runner_timeout=_coerce_positive_int(runner.get("timeout", 600), default=600, field="runner.timeout"),
            cases_path=str(data_cfg.get("cases", "")),
            outputs_path=str(data_cfg.get("outputs", "") or ""),
            error_signals_path=str(data_cfg.get("error_signals", "")),
            traces_path=str(data_cfg.get("traces", "") or ""),
            auto_discover=bool(artifacts.get("auto_discover", True)),
            include=list(artifacts.get("include", []) or []),
            exclude=list(artifacts.get("exclude", []) or []),
            marked_artifacts=_normalize_marked_artifacts(artifacts.get("marked", {})),
            safety_mode=str(safety.get("mode", "auto_with_rollback")),
            min_evaluation_score=_coerce_float(safety.get("min_evaluation_score", 0.0), default=0.0, field="safety.min_evaluation_score"),
            adapters_path=str(adapters.get("path", adapters.get("factory", "")) or ""),
            raw=data,
        )

    @classmethod
    def load(cls, path: str | Path) -> "EmbeddedConfig":
        path = Path(path).resolve()
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError as exc:
            raise FileNotFoundError(f"config file not found: {path}") from exc
        except OSError as exc:
            raise OSError(f"could not read config file {path}: {exc}") from exc
        try:
            if path.suffix.lower() == ".json":
                return cls.from_dict(json.loads(text), base_dir=path.parent)
            return cls.from_dict(_parse_simple_yaml(text), base_dir=path.parent)
        except json.JSONDecodeError as exc:
            raise ValueError(f"invalid JSON config {path}: {exc}") from exc

    def resolve(self, value: str) -> Path:
        path = Path(value)
        if path.is_absolute():
            return path
        return self.project_root / path


def _parse_simple_yaml(text: str) -> Dict[str, Any]:
    """Parse the small YAML subset used by slo.yaml without hard dependency.

    Supports nested dictionaries by indentation, scalar strings/bools/numbers,
    inline lists, and block lists such as ``include:`` followed by ``- path``.
    This intentionally remains small, but it covers the low-touch ``slo.yaml``
    contract without requiring PyYAML in host projects.
    """
    root: Dict[str, Any] = {}
    stack: List[tuple[int, Any]] = [(-1, root)]
    lines = _significant_yaml_lines(text)
    for line_index, (indent, stripped) in enumerate(lines):
        while stack and indent <= stack[-1][0]:
            stack.pop()
        parent = stack[-1][1]
        if stripped.startswith("- "):
            if not isinstance(parent, list):
                continue
            parent.append(_coerce_scalar(stripped[2:].strip()))
            continue
        key, sep, value = stripped.partition(":")
        if not sep or not isinstance(parent, dict):
            continue
        if value.strip() == "":
            child: Any = [] if _next_line_is_list(lines, line_index, indent) else {}
            parent[key] = child
            stack.append((indent, child))
        else:
            parent[key] = _coerce_scalar(value.strip())
    return root


def _coerce_float(value: Any, default: float, field: str) -> float:
    if value is None or value == "":
        return default
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} must be a number, got {value!r}") from exc


def _coerce_positive_int(value: Any, default: int, field: str) -> int:
    if value is None or value == "":
        return default
    try:
        result = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} must be an integer, got {value!r}") from exc
    if result <= 0:
        raise ValueError(f"{field} must be a positive integer, got {result}")
    return result


def _normalize_marked_artifacts(value: Any) -> Dict[str, str]:
    if not value:
        return {}
    if isinstance(value, dict):
        return {str(path): str(kind) for path, kind in value.items()}
    return {}


def _significant_yaml_lines(text: str) -> List[tuple[int, str]]:
    lines = []
    for raw_line in text.splitlines():
        line = _strip_yaml_comment(raw_line).rstrip()
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip(" "))
        lines.append((indent, line.strip()))
    return lines


def _strip_yaml_comment(line: str) -> str:
    quote = ""
    escaped = False
    for index, char in enumerate(line):
        if escaped:
            escaped = False
            continue
        if char == "\\":
            escaped = True
            continue
        if char in {"'", '"'}:
            if quote == char:
                quote = ""
            elif not quote:
                quote = char
            continue
        if char == "#" and not quote:
            return line[:index]
    return line


def _next_line_is_list(lines: List[tuple[int, str]], line_index: int, indent: int) -> bool:
    if line_index + 1 >= len(lines):
        return False
    next_indent, next_stripped = lines[line_index + 1]
    return next_indent > indent and next_stripped.startswith("- ")


def _coerce_scalar(value: str) -> Any:
    if value in {"true", "True"}:
        return True
    if value in {"false", "False"}:
        return False
    if value.startswith("[") and value.endswith("]"):
        inner = value[1:-1].strip()
        if not inner:
            return []
        return [_coerce_scalar(item.strip()) for item in _split_inline_list(inner)]
    if (value.startswith('"') and value.endswith('"')) or (value.startswith("'") and value.endswith("'")):
        return value[1:-1]
    try:
        if "." in value:
            return float(value)
        return int(value)
    except ValueError:
        pass
    return value


def _split_inline_list(value: str) -> List[str]:
    items = []
    current = []
    quote = ""
    escaped = False
    for char in value:
        if escaped:
            current.append(char)
            escaped = False
            continue
        if char == "\\":
            current.append(char)
            escaped = True
            continue
        if char in {"'", '"'}:
            current.append(char)
            if quote == char:
                quote = ""
            elif not quote:
                quote = char
            continue
        if char == "," and not quote:
            items.append("".join(current).strip())
            current = []
            continue
        current.append(char)
    items.append("".join(current).strip())
    return [item for item in items if item]
