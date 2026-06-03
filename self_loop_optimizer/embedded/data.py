# -*- coding: utf-8 -*-
"""Adaptive data ingestion for cases and error signals."""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List

from self_loop_optimizer.embedded.models import ErrorSignal, TraceEvent


@dataclass
class Case:
    """A normalized task/input sample from arbitrary host data."""

    case_id: str
    input: Any
    expected: Any = None
    raw: Dict[str, Any] = field(default_factory=dict)


class AdaptiveDataAdapter:
    """Load cases and errors from JSONL, JSON, CSV, TSV, or plain text."""

    def load_cases(self, path: str | Path) -> List[Case]:
        path = Path(path)
        rows = self._load_rows(path)
        cases = []
        for index, row in enumerate(rows, start=1):
            if isinstance(row, dict):
                case_id = str(row.get("id", row.get("case_id", index)))
                input_value = row.get("input", row.get("dialogue", row.get("content", row.get("text", row))))
                expected = row.get("expected", row.get("ground_truth", row.get("label")))
                cases.append(Case(case_id=case_id, input=input_value, expected=expected, raw=row))
            else:
                cases.append(Case(case_id=str(index), input=row, raw={"text": row}))
        return cases

    def load_error_signals(self, path: str | Path) -> List[ErrorSignal]:
        rows = self._load_rows(Path(path))
        signals = []
        for index, row in enumerate(rows, start=1):
            if isinstance(row, dict):
                signal = ErrorSignal.from_dict(row)
                if not signal.case_id:
                    signal.case_id = str(index)
                signals.append(signal)
            else:
                signals.append(ErrorSignal(case_id=str(index), message=str(row), source="text"))
        return signals

    def load_outputs(self, path: str | Path) -> List[Dict[str, Any]]:
        rows = self._load_rows(Path(path))
        outputs = []
        for row in rows:
            if isinstance(row, dict):
                outputs.append(row)
            else:
                outputs.append({"text": row})
        return outputs

    def load_traces(self, path: str | Path) -> List[TraceEvent]:
        rows = self._load_rows(Path(path))
        events = []
        for index, row in enumerate(rows, start=1):
            if isinstance(row, dict):
                event = TraceEvent.from_dict(row)
                if not event.step_id:
                    event.step_id = str(index)
                events.append(event)
            else:
                events.append(TraceEvent(step_id=str(index), message=str(row), event_type="text"))
        return events

    def _load_rows(self, path: Path) -> List[Any]:
        if not path.exists():
            return []
        suffix = path.suffix.lower()
        try:
            raw_text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return []
        if suffix == ".jsonl":
            rows: List[Any] = []
            for line in raw_text.splitlines():
                if not line.strip():
                    continue
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError:
                    # Tolerate a malformed line instead of aborting the run.
                    rows.append({"text": line})
            return rows
        if suffix == ".json":
            try:
                data = json.loads(raw_text)
            except json.JSONDecodeError:
                return []
            if isinstance(data, list):
                return data
            if isinstance(data, dict):
                for key in ("cases", "data", "items", "errors", "error_signals"):
                    if isinstance(data.get(key), list):
                        return data[key]
                return [data]
            # Scalar JSON (string/number/bool): wrap as a single row.
            return [data]
        if suffix in {".csv", ".tsv"}:
            delimiter = "\t" if suffix == ".tsv" else ","
            try:
                with path.open(newline="", encoding="utf-8", errors="replace") as f:
                    return list(csv.DictReader(f, delimiter=delimiter))
            except (OSError, csv.Error):
                return []
        return [line for line in raw_text.splitlines() if line.strip()]
