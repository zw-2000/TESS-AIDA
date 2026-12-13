"""Embed approved walkthroughs into the walkthrough collection (plan 3.3 and 4.3, check D4)."""
from __future__ import annotations

from pathlib import Path

from ..vectorstore import ChromaStore, Document
from .labels import Labels
from .models import load_guide_file, validate


def publish(root: str | Path, labels: Labels, store: ChromaStore) -> int:
    """One document per approved walkthrough. Refuses to publish anything if any approved entry
    fails validation against the current label file (e.g. a marker that no longer exists)."""
    docs: list[Document] = []
    errors: list[str] = []
    for path in sorted((Path(root) / "approved").glob("*.yaml")):
        gf = load_guide_file(path)
        approved = [w for w in gf.walkthroughs if w.status == "approved"]
        errors += [f"{path.name}: {e}" for e in validate(approved, labels.by_marker)]
        docs += [Document("\n".join([w.goal, *w.synonyms, *(s.text for s in w.steps)]),
                          {"id": w.id, "guide_version": w.source.guide_version, "permission": w.permission,
                           "has_unmapped": any(not s.marker for s in w.steps), "source": gf.guide["file"]})
                 for w in approved]
    if errors:
        raise ValueError("publish refused, fix these first: " + "; ".join(errors))
    # Documents of the same guide file replace the ones published before (ChromaStore keys on "source").
    # shortcut: a guide whose approved set becomes empty keeps its old documents; clear them by hand if that happens.
    return store.add_documents(docs) if docs else 0
