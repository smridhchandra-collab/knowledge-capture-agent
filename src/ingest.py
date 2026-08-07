"""Stage 2 — ingestion + chunking.

Loads the two corpora (work artifacts, official SOPs) and splits each document on
its own section headings rather than at a fixed character width. Every chunk keeps
the metadata later stages need: where it came from, when, what kind of document it
is, and who wrote it.

Run `python -m src.ingest` to inspect the chunks.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

CORPUS_DIR = Path(__file__).resolve().parent.parent / "corpus"

# A section shorter than this gets merged forward into the next one: a two-line
# "## Status" block embeds poorly on its own and retrieves noisily.
MIN_CHUNK_CHARS = 400
# A section longer than this gets split on paragraph boundaries. Nothing in this
# corpus should hit it, but a real corpus will.
MAX_CHUNK_CHARS = 1800

SECTION_RE = re.compile(r"^##\s+(.*)$")
TITLE_RE = re.compile(r"^#\s+(.*)$")
FRONTMATTER_RE = re.compile(r"^([A-Za-z][A-Za-z /]*):\s*(.*)$")


@dataclass
class Chunk:
    """One retrievable unit of text plus the metadata that makes it citable."""

    chunk_id: str
    text: str
    metadata: dict = field(default_factory=dict)


@dataclass
class Document:
    path: Path
    title: str
    frontmatter: dict
    sections: list[tuple[str, str]]  # (heading, body)


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------


def parse_document(path: Path) -> Document:
    """Split a corpus file into title, `Key: Value` front matter, and ## sections."""
    lines = path.read_text(encoding="utf-8").splitlines()

    title = ""
    frontmatter: dict = {}
    sections: list[tuple[str, str]] = []
    heading, body = "(preamble)", []
    in_frontmatter = True
    last_key = None

    for line in lines:
        if not title and (m := TITLE_RE.match(line)):
            title = m.group(1).strip()
            continue

        if m := SECTION_RE.match(line):
            if body_text := "\n".join(body).strip():
                sections.append((heading, body_text))
            heading, body = m.group(1).strip(), []
            in_frontmatter = False
            continue

        # Front matter is the `Date:` / `Type:` / `SOP ID:` block that sits between
        # the title and the first section heading.
        if in_frontmatter and (m := FRONTMATTER_RE.match(line)):
            last_key = m.group(1).strip().lower()
            frontmatter[last_key] = m.group(2).strip()
            continue

        # A wrapped front-matter value (e.g. an Attendees list running onto a
        # second line) belongs to the key above it, not to a phantom section.
        if in_frontmatter and last_key and line.strip():
            frontmatter[last_key] += " " + line.strip()
            continue

        body.append(line)

    if body_text := "\n".join(body).strip():
        sections.append((heading, body_text))

    return Document(path=path, title=title, frontmatter=frontmatter, sections=sections)


def build_metadata(doc: Document, doc_type: str) -> dict:
    """Flatten a document's front matter into Chroma-safe scalar metadata."""
    fm = doc.frontmatter
    raw_date = fm.get("date") or fm.get("effective date") or ""

    meta = {
        "source": doc.path.name,
        "doc_type": doc_type,  # "artifact" or "sop"
        "title": doc.title,
        "date": raw_date,
        # Integer form (YYYYMMDD) so Chroma can do numeric range filters for the
        # 30/60/90-day recency windows; Chroma cannot compare date strings.
        "date_int": int(raw_date.replace("-", "")) if raw_date else 0,
    }

    if doc_type == "artifact":
        meta["artifact_type"] = fm.get("type", "note")  # email/note/decision/incident
        meta["source_role"] = fm.get("author") or fm.get("from") or "unknown"
    else:
        meta["sop_id"] = fm.get("sop id", "")
        meta["equipment"] = fm.get("equipment", "")
        meta["source_role"] = fm.get("owner", "unknown")  # the SOP's owning function
        meta["revision"] = fm.get("revision", "")

    return meta


# ---------------------------------------------------------------------------
# Chunking
# ---------------------------------------------------------------------------


def _context_header(meta: dict) -> str:
    """A one-line provenance banner prepended to every chunk.

    Without it a chunk reading "Dropped the torque down to 38" is unmoored: the
    embedding has no idea it concerns a case packer, and the LLM reading it later
    has nothing to cite. Cheap to add, and it measurably improves retrieval.
    """
    if meta["doc_type"] == "sop":
        return f"[SOP {meta['sop_id']} | {meta['title']} | owner: {meta['source_role']}]"
    return (
        f"[ARTIFACT {meta['artifact_type']} | {meta['title']} "
        f"| {meta['date']} | {meta['source_role']}]"
    )


def _split_oversize(heading: str, body: str) -> list[tuple[str, str]]:
    """Split a too-long section on paragraph boundaries, never mid-sentence."""
    if len(body) <= MAX_CHUNK_CHARS:
        return [(heading, body)]

    parts, current = [], ""
    for para in body.split("\n\n"):
        if current and len(current) + len(para) > MAX_CHUNK_CHARS:
            parts.append(current.strip())
            current = ""
        current += para + "\n\n"
    if current.strip():
        parts.append(current.strip())

    return [(f"{heading} (part {i}/{len(parts)})", p) for i, p in enumerate(parts, 1)]


def chunk_document(doc: Document, doc_type: str) -> list[Chunk]:
    """Turn one document into section-aligned chunks, merging the runts."""
    meta = build_metadata(doc, doc_type)
    header = _context_header(meta)

    # Merge forward: accumulate sections until the buffer is substantial enough
    # to stand on its own as a retrieval unit.
    merged: list[tuple[str, str]] = []
    pending_headings: list[str] = []
    pending_body: list[str] = []

    for heading, body in doc.sections:
        pending_headings.append(heading)
        pending_body.append(f"## {heading}\n{body}")
        if len("\n\n".join(pending_body)) >= MIN_CHUNK_CHARS:
            merged.append((" + ".join(pending_headings), "\n\n".join(pending_body)))
            pending_headings, pending_body = [], []

    if pending_body:  # trailing runt: attach to the previous chunk if there is one
        tail = (" + ".join(pending_headings), "\n\n".join(pending_body))
        if merged:
            prev_h, prev_b = merged[-1]
            merged[-1] = (f"{prev_h} + {tail[0]}", f"{prev_b}\n\n{tail[1]}")
        else:
            merged.append(tail)

    chunks = []
    for heading, body in merged:
        for sub_heading, sub_body in _split_oversize(heading, body):
            i = len(chunks)
            chunks.append(
                Chunk(
                    chunk_id=f"{doc.path.stem}::{i}",
                    text=f"{header}\n\n{sub_body}",
                    metadata={**meta, "section": sub_heading, "section_index": i},
                )
            )
    return chunks


def load_chunks(corpus_dir: Path = CORPUS_DIR) -> list[Chunk]:
    """Load and chunk both corpora. This is the entry point Stage 3 calls."""
    chunks: list[Chunk] = []
    for subdir, doc_type in (("artifacts", "artifact"), ("sops", "sop")):
        for path in sorted((corpus_dir / subdir).glob("*.md")):
            chunks.extend(chunk_document(parse_document(path), doc_type))
    return chunks


# ---------------------------------------------------------------------------
# Inspection CLI
# ---------------------------------------------------------------------------


def main() -> None:
    import argparse

    ap = argparse.ArgumentParser(description="Inspect corpus chunking.")
    ap.add_argument("--full", action="store_true", help="print full chunk text")
    ap.add_argument("--grep", help="only show chunks whose text contains this string")
    args = ap.parse_args()

    chunks = load_chunks()
    if args.grep:
        chunks = [c for c in chunks if args.grep.lower() in c.text.lower()]

    print(f"{len(chunks)} chunks\n")
    print(f"{'chunk_id':<46} {'type':<9} {'date':<11} {'chars':>5}  section")
    print("-" * 118)
    for c in chunks:
        m = c.metadata
        print(
            f"{c.chunk_id:<46} {m['doc_type']:<9} {m['date']:<11} "
            f"{len(c.text):>5}  {m['section'][:44]}"
        )

    if args.full:
        for c in chunks:
            print("\n" + "=" * 100)
            print(c.chunk_id, "|", c.metadata)
            print("-" * 100)
            print(c.text)

    sizes = [len(c.text) for c in chunks]
    docs = {c.metadata["source"] for c in chunks}
    print(
        f"\n{len(docs)} documents -> {len(chunks)} chunks | "
        f"chars min {min(sizes)} / median {sorted(sizes)[len(sizes) // 2]} / max {max(sizes)}"
    )


if __name__ == "__main__":
    main()
