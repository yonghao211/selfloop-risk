# -*- coding: utf-8 -*-
"""Markdown-first memory backend with optional semantic (embedding) retrieval."""

from __future__ import annotations

import json
import math
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple


@dataclass
class MemorySearchHit:
    path: Path
    content: str
    score: int = 0


@dataclass
class EmbeddedMemorySearchResult:
    """MemAPO-style memory result for embedded optimization."""

    strategy_matches: List[MemorySearchHit] = field(default_factory=list)
    error_matches: List[MemorySearchHit] = field(default_factory=list)
    memory_prompt: str = ""

    @property
    def hit_count(self) -> int:
        return len(self.strategy_matches) + len(self.error_matches)


class MarkdownGrepMemoryBackend:
    """Markdown memory store with grep + optional embedding semantic search.

    Retrieval order:

    1. If an LLM provider with embeddings is available, rank lessons by cosine
       similarity against a query embedding (true semantic retrieval).
    2. Otherwise fall back to ``rg``/grep keyword matching.
    3. Otherwise fall back to a pure-Python keyword scorer.

    Embeddings are cached on disk next to the lessons so repeated runs do not
    re-embed unchanged documents.
    """

    def __init__(self, memory_dir: str | Path, max_docs: int = 100, llm_provider=None):
        self._memory_dir = Path(memory_dir)
        self._max_docs = max_docs
        self._llm = llm_provider
        self._memory_dir.mkdir(parents=True, exist_ok=True)
        self._embedding_cache_path = self._memory_dir / ".embeddings.json"

    def write_lesson(self, title: str, content: str) -> Path:
        slug = self._slugify(title)
        path = self._memory_dir / f"{slug}.md"
        try:
            path.write_text(f"# {title}\n\n{content.strip()}\n", encoding="utf-8")
        except OSError:
            return path
        self._enforce_limit()
        self._invalidate_embedding(path)
        return path

    def promote_lesson(self, title: str, content: str) -> Path:
        return self.write_lesson(title, content)

    def search(self, query: str, limit: int = 5) -> List[MemorySearchHit]:
        semantic = self._semantic_search(query, limit=limit)
        if semantic:
            return semantic
        terms = [term.lower() for term in re.findall(r"[\w\u4e00-\u9fff]+", query) if term.strip()]
        if not terms:
            return []
        hits = self._rg_search(" ".join(terms))
        if not hits:
            hits = self._python_search(terms)
        return hits[:limit]

    def search_context(self, query: str, limit: int = 5) -> EmbeddedMemorySearchResult:
        hits = self.search(query, limit=limit)
        strategies = [hit for hit in hits if "strategy" in hit.path.name or "lesson" in hit.path.name]
        errors = [hit for hit in hits if hit not in strategies]
        if not strategies and hits:
            strategies = hits
        prompt_lines = ["### 可复用策略"]
        prompt_lines.extend(f"- {hit.path.name}: {hit.content[:240].strip()}" for hit in strategies[:3])
        prompt_lines.append("### 需避免错误")
        prompt_lines.extend(f"- {hit.path.name}: {hit.content[:240].strip()}" for hit in errors[:3])
        return EmbeddedMemorySearchResult(
            strategy_matches=strategies[:3],
            error_matches=errors[:3],
            memory_prompt="\n".join(prompt_lines),
        )

    # ------------------------------------------------------------------
    # Semantic retrieval
    # ------------------------------------------------------------------
    def _semantic_search(self, query: str, limit: int) -> List[MemorySearchHit]:
        if not (self._llm and getattr(self._llm, "available", False) and query.strip()):
            return []
        docs = self._load_documents()
        if not docs:
            return []
        doc_vectors = self._document_embeddings(docs)
        if not doc_vectors:
            return []
        query_vectors = self._llm.embed([query])
        if not query_vectors:
            return []
        query_vector = query_vectors[0]
        scored: List[Tuple[float, Path, str]] = []
        for path, content in docs:
            vector = doc_vectors.get(path.name)
            if not vector:
                continue
            scored.append((_cosine(query_vector, vector), path, content))
        if not scored:
            return []
        scored.sort(key=lambda item: item[0], reverse=True)
        # Discard clearly-unrelated matches; cosine on real text is usually >0.2.
        hits = [
            MemorySearchHit(path=path, content=content, score=int(round(sim * 100)))
            for sim, path, content in scored
            if sim > 0.15
        ]
        return hits[:limit]

    def _document_embeddings(self, docs: List[Tuple[Path, str]]) -> Dict[str, List[float]]:
        cache = self._load_embedding_cache()
        missing = [(path, content) for path, content in docs if path.name not in cache]
        if missing:
            vectors = self._llm.embed([content for _, content in missing])
            if vectors and len(vectors) == len(missing):
                for (path, _content), vector in zip(missing, vectors):
                    cache[path.name] = vector
                self._save_embedding_cache(cache)
        # Only return embeddings for documents that still exist.
        names = {path.name for path, _ in docs}
        return {name: vector for name, vector in cache.items() if name in names}

    def _load_documents(self) -> List[Tuple[Path, str]]:
        docs = []
        for path in sorted(self._memory_dir.glob("*.md")):
            try:
                docs.append((path, path.read_text(encoding="utf-8", errors="replace")))
            except OSError:
                continue
        return docs

    def _load_embedding_cache(self) -> Dict[str, List[float]]:
        if not self._embedding_cache_path.exists():
            return {}
        try:
            data = json.loads(self._embedding_cache_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, ValueError):
            return {}
        if not isinstance(data, dict):
            return {}
        return {str(name): [float(v) for v in vector] for name, vector in data.items() if isinstance(vector, list)}

    def _save_embedding_cache(self, cache: Dict[str, List[float]]) -> None:
        try:
            self._embedding_cache_path.write_text(
                json.dumps(cache, ensure_ascii=False), encoding="utf-8"
            )
        except OSError:
            pass

    def _invalidate_embedding(self, path: Path) -> None:
        cache = self._load_embedding_cache()
        if path.name in cache:
            del cache[path.name]
            self._save_embedding_cache(cache)

    # ------------------------------------------------------------------
    # Keyword retrieval (fallback)
    # ------------------------------------------------------------------
    def _rg_search(self, query: str) -> List[MemorySearchHit]:
        try:
            completed = subprocess.run(
                ["rg", "-i", "--files-with-matches", query, str(self._memory_dir)],
                text=True,
                capture_output=True,
                check=False,
                timeout=10,
            )
        except (FileNotFoundError, OSError, subprocess.TimeoutExpired):
            return []
        hits = []
        for line in completed.stdout.splitlines():
            path = Path(line)
            if path.exists() and path.suffix == ".md":
                try:
                    content = path.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                hits.append(MemorySearchHit(path=path, content=content, score=1))
        return hits

    def _python_search(self, terms: List[str]) -> List[MemorySearchHit]:
        hits = []
        for path in self._memory_dir.glob("*.md"):
            try:
                content = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            lowered = content.lower()
            score = sum(1 for term in terms if term in lowered)
            if score:
                hits.append(MemorySearchHit(path=path, content=content, score=score))
        return sorted(hits, key=lambda hit: (-hit.score, hit.path.name))

    def _enforce_limit(self) -> None:
        files = sorted(self._memory_dir.glob("*.md"), key=lambda path: path.stat().st_mtime, reverse=True)
        for path in files[self._max_docs :]:
            try:
                path.unlink()
            except OSError:
                continue
            self._invalidate_embedding(path)

    def _slugify(self, title: str) -> str:
        slug = re.sub(r"[^a-zA-Z0-9\u4e00-\u9fff]+", "-", title.strip()).strip("-").lower()
        return slug or "lesson"


def _cosine(a: List[float], b: List[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)
