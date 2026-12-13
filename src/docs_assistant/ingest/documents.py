"""Upload Document Pipeline: PDF -> text -> chunks (1000/200) -> embeddings -> Chroma.

n8n nodes: On form submission -> Split Files -> Extract from File (pdf) ->
Chroma Vector Store: Document Insert (+ Default Document Loader, Recursive Character Text
Splitter, Embeddings Document).
"""
from __future__ import annotations

import io
import logging
from dataclasses import dataclass

from ..splitter import RecursiveCharacterTextSplitter
from ..vectorstore import ChromaStore, Document

log = logging.getLogger(__name__)


@dataclass
class UploadedFile:
    """One item out of the "Split Files" code node."""

    filename: str
    mimetype: str
    data: bytes

    @property
    def size(self) -> int:
        return len(self.data)


def is_pdf(data: bytes) -> bool:
    return data[:1024].lstrip().startswith(b"%PDF")


def extract_pdf_text(data: bytes) -> tuple[str, int]:
    """"Extract from File" (operation pdf). Pages are joined with a blank line, like pdf-parse."""
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    pages = [(p.extract_text() or "") for p in reader.pages]
    return "\n\n".join(pages), len(pages)


def ingest_pdf(file: UploadedFile, store: ChromaStore, splitter: RecursiveCharacterTextSplitter) -> int:
    if not is_pdf(file.data):
        raise ValueError(f"{file.filename}: only PDF files are supported (the workflow extracts PDFs)")
    text, numpages = extract_pdf_text(file.data)
    chunks = splitter.split_text(text)
    docs = [
        Document(c, {"source": file.filename, "mimetype": file.mimetype, "numpages": numpages, "chunk": i})
        for i, c in enumerate(chunks)
    ]
    if not docs:
        log.warning("%s: no text extracted (scanned PDF?)", file.filename)
        return 0
    return store.add_documents(docs)


def ingest_files(files: list[UploadedFile], store: ChromaStore,
                 splitter: RecursiveCharacterTextSplitter) -> list[dict]:
    """Run every uploaded file through the pipeline; one result entry per file."""
    results = []
    for f in files:
        try:
            n = ingest_pdf(f, store, splitter)
            results.append({"filename": f.filename, "mimetype": f.mimetype, "size": f.size, "chunks": n})
        except Exception as exc:
            log.exception("Ingest failed for %s", f.filename)
            msg = str(exc) if isinstance(exc, ValueError) else "could not be processed (see the server log)"
            results.append({"filename": f.filename, "mimetype": f.mimetype, "size": f.size, "error": msg})
    return results
