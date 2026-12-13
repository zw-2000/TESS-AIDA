"""Port of LangChain JS's RecursiveCharacterTextSplitter (used by both splitter nodes).

n8n's "Recursive Character Text Splitter" node wraps LangChain's splitter with the default
separators ["\\n\\n", "\\n", " ", ""], length = number of characters, whitespace stripped
from each chunk.
"""
from __future__ import annotations

import logging
import re
from typing import Iterable

log = logging.getLogger(__name__)

DEFAULT_SEPARATORS = ["\n\n", "\n", " ", ""]


class RecursiveCharacterTextSplitter:
    def __init__(
        self,
        chunk_size: int = 1000,
        chunk_overlap: int = 200,
        separators: list[str] | None = None,
        keep_separator: bool = True,
    ) -> None:
        if chunk_overlap >= chunk_size:
            raise ValueError("Cannot have chunk_overlap >= chunk_size")
        self.chunk_size = chunk_size
        self.chunk_overlap = chunk_overlap
        self.separators = separators or list(DEFAULT_SEPARATORS)
        self.keep_separator = keep_separator

    # ----- public -----
    def split_text(self, text: str) -> list[str]:
        return self._split_text(text, self.separators)

    def split_documents(self, docs: Iterable[tuple[str, dict]]) -> list[tuple[str, dict]]:
        out: list[tuple[str, dict]] = []
        for text, meta in docs:
            for i, chunk in enumerate(self.split_text(text)):
                out.append((chunk, {**meta, "chunk": i}))
        return out

    # ----- internals (mirror LangChain JS, which is what n8n runs) -----
    def _split_on_separator(self, text: str, separator: str) -> list[str]:
        if separator:
            if self.keep_separator:
                # JS: text.split(new RegExp(`(?=${escaped})`)) -> split *before* each separator
                splits = re.split(f"(?={re.escape(separator)})", text)
            else:
                splits = text.split(separator)
        else:
            splits = list(text)
        return [s for s in splits if s != ""]

    @staticmethod
    def _join(docs: list[str], separator: str) -> str | None:
        text = separator.join(docs).strip()
        return text or None

    def _merge_splits(self, splits: Iterable[str], separator: str) -> list[str]:
        sep_len = len(separator)
        docs: list[str] = []
        current: list[str] = []
        total = 0
        for d in splits:
            d_len = len(d)
            if total + d_len + len(current) * sep_len > self.chunk_size:
                if total > self.chunk_size:
                    log.debug("Created a chunk of size %d, which is longer than %d", total, self.chunk_size)
                if current:
                    doc = self._join(current, separator)
                    if doc is not None:
                        docs.append(doc)
                    while total > self.chunk_overlap or (
                        total + d_len + len(current) * sep_len > self.chunk_size and total > 0
                    ):
                        total -= len(current[0])
                        current.pop(0)
            current.append(d)
            total += d_len
        doc = self._join(current, separator)
        if doc is not None:
            docs.append(doc)
        return docs

    def _split_text(self, text: str, separators: list[str]) -> list[str]:
        final: list[str] = []
        separator = separators[-1]
        new_separators: list[str] | None = None
        for i, s in enumerate(separators):
            if s == "":
                separator = s
                break
            if s in text:
                separator = s
                new_separators = separators[i + 1 :]
                break
        splits = self._split_on_separator(text, separator)
        merge_sep = "" if self.keep_separator else separator
        good: list[str] = []
        for s in splits:
            if len(s) < self.chunk_size:
                good.append(s)
            else:
                if good:
                    final.extend(self._merge_splits(good, merge_sep))
                    good = []
                if not new_separators:
                    final.append(s)
                else:
                    final.extend(self._split_text(s, new_separators))
        if good:
            final.extend(self._merge_splits(good, merge_sep))
        return final
