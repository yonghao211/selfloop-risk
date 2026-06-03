# -*- coding: utf-8 -*-
"""Node-aware patch application for host artifacts."""

from __future__ import annotations

import re
from pathlib import Path
from typing import List

from self_loop_optimizer.embedded.models import ArtifactNode


class PatchApplier:
    """Apply generated patches near the target node instead of file end."""

    def apply_node_patch(self, original: str, node: ArtifactNode | None, patch_text: str) -> str:
        if patch_text in original:
            return original
        if self._has_existing_patch_block(original):
            return self._replace_existing_patch_block(original, patch_text, node)
        if node and self._is_code_like(node.source_path):
            return self._append_code_comment(original, patch_text, node.source_path)
        if node is None:
            return self._append(original, patch_text)
        lines = original.splitlines()
        insert_at = max(node.end_line, node.start_line, 1)
        insert_at = min(insert_at, len(lines))
        patch_lines = patch_text.splitlines()
        new_lines = lines[:insert_at] + patch_lines + lines[insert_at:]
        trailing = "\n" if original.endswith("\n") else ""
        return "\n".join(new_lines) + trailing

    def _append(self, original: str, patch_text: str) -> str:
        suffix = "" if original.endswith("\n") else "\n"
        return f"{original}{suffix}\n{patch_text}\n"

    def _append_code_comment(self, original: str, patch_text: str, source_path: str) -> str:
        suffix = "" if original.endswith("\n") else "\n"
        marker = self._comment_marker(source_path)
        commented = "\n".join(f"{marker} {line}" if line else marker for line in patch_text.splitlines())
        return f"{original}{suffix}\n{commented}\n"

    def _is_code_like(self, source_path: str) -> bool:
        suffix = Path(source_path).suffix.lower()
        return suffix in {".py", ".js", ".ts", ".tsx", ".jsx", ".sh"}

    def _comment_marker(self, source_path: str) -> str:
        suffix = Path(source_path).suffix.lower()
        if suffix in {".py", ".sh"}:
            return "#"
        return "//"

    def _has_existing_patch_block(self, original: str) -> bool:
        return "SLO AUTO-OPTIMIZATION PATCH" in original

    def _replace_existing_patch_block(self, original: str, patch_text: str, node: ArtifactNode | None) -> str:
        lines = original.splitlines()
        blocks = self._patch_block_ranges(lines)
        if not blocks:
            return original
        rendered = self._render_patch_for_file(patch_text, node)
        cleaned_lines = []
        insert_at = 0
        block_index = 0
        index = 0
        while index < len(lines):
            if block_index < len(blocks) and index == blocks[block_index][0]:
                if block_index == 0:
                    insert_at = len(cleaned_lines)
                index = blocks[block_index][1]
                block_index += 1
                continue
            cleaned_lines.append(lines[index])
            index += 1
        new_lines = cleaned_lines[:insert_at] + rendered.splitlines() + cleaned_lines[insert_at:]
        trailing = "\n" if original.endswith("\n") else ""
        return "\n".join(new_lines) + trailing

    def _patch_block_ranges(self, lines: List[str]) -> List[tuple[int, int]]:
        ranges: List[tuple[int, int]] = []
        start = None
        for index, line in enumerate(lines):
            if "SLO AUTO-OPTIMIZATION PATCH" in line and start is None:
                start = index
                continue
            if start is not None and "END SLO AUTO-OPTIMIZATION PATCH" in line:
                ranges.append((start, index + 1))
                start = None
        return ranges

    def _render_patch_for_file(self, patch_text: str, node: ArtifactNode | None) -> str:
        if node and self._is_code_like(node.source_path):
            return patch_text
        return patch_text.strip()
