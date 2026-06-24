"""Corpus chunking — split cleaned docs into self-contained chunks for embedding.

Symbol-boundary chunking strategy
----------------------------------
All 13 cleaned files use a consistent section separator: 80 equals signs
(================================================================================).
This separator is authoritative — it comes from Blender's own documentation
authoring system, not from the normalization script. Each block represents one
class, one operator group, or one concept: exactly the retrieval unit that a
developer query targets.

Why this strategy is correct for this corpus
--------------------------------------------
Queries are symbol-specific ("how does bpy.types.Mesh work?"). One symbol per
chunk means a retrieval hit delivers the exact reference entry needed.
symbol_name metadata filtering (US-19) is meaningful only when chunk boundaries
align to symbol boundaries. No heuristic construction is needed because the
authoritative separator is already present in every cleaned file.

Alternatives rejected: fixed-size/sliding-window (cuts symbol definitions at
arbitrary character counts), semantic chunking (circular dependency with US-18,
non-deterministic), sentence splitter (API docs are not grammatical prose),
RecursiveCharacterTextSplitter (ignores the authoritative separator).

Token estimation: len(text) // 4. Standard char/4 approximation for BERT-style
tokenizers on mixed technical + English text. Intentionally underestimates
slightly so the MAX_TOKENS guard is conservative rather than aggressive.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

_SEPARATOR = "=" * 80
_SEPARATOR_PATTERN = f"\n{_SEPARATOR}\n"


@dataclass
class Chunk:
    chunk_id: str
    filename: str
    chunk_index: int
    text: str
    token_estimate: int
    symbol_name: str
    version: str
    source_url: str
    content_type: str
    section_slug: str
    chunked_at: str


def _estimate_tokens(text: str) -> int:
    return len(text) // 4


def _split_on_separator(text: str) -> list[str]:
    """Split on the 80-char separator; return only content segments (those with '# ').

    Title-only segments (no '# ' substring) are discarded. Content segments already
    include the '# Heading' line, so no information is lost by this discard.
    """
    parts = text.split(_SEPARATOR_PATTERN)
    result: list[str] = []
    for part in parts:
        stripped = part.strip()
        if stripped and "# " in stripped:
            result.append(stripped)
    return result


def _merge_thin(segments: list[str], min_tokens: int) -> list[str]:
    """Forward-merge: defer each thin segment into the following one.

    A thin segment (token_estimate < min_tokens) is held and prepended to the
    next segment. If the last segment is still thin after merging, it is appended
    to the preceding chunk so no content is dropped.
    """
    if not segments:
        return []
    result: list[str] = []
    deferred: str | None = None
    for seg in segments:
        if deferred is not None:
            seg = deferred + "\n\n" + seg
            deferred = None
        if _estimate_tokens(seg) < min_tokens:
            deferred = seg
        else:
            result.append(seg)
    if deferred is not None:
        if result:
            result[-1] = result[-1] + "\n\n" + deferred
        else:
            result.append(deferred)
    return result


def _split_at_line(text: str, max_tokens: int) -> list[str]:
    """Recursively bisect at the line boundary nearest the midpoint."""
    if _estimate_tokens(text) <= max_tokens:
        return [text]
    lines = text.splitlines()
    if len(lines) <= 1:
        return [text]
    mid = len(lines) // 2
    first = "\n".join(lines[:mid])
    second = "\n".join(lines[mid:])
    result: list[str] = []
    if first.strip():
        result.extend(_split_at_line(first, max_tokens))
    if second.strip():
        result.extend(_split_at_line(second, max_tokens))
    return result


def _split_thick(segment: str, max_tokens: int) -> list[str]:
    """Split segments exceeding max_tokens at paragraph then line boundaries.

    Paragraphs are accumulated greedily: gather until adding the next would
    exceed max_tokens, then flush. This keeps the number of output chunks
    proportional to the segment size rather than to the number of blank lines
    in the source (API docs use many single-line blank-delimited fields).
    No split point falls inside a line. A line is the unit of minimum integrity.
    """
    if _estimate_tokens(segment) <= max_tokens:
        return [segment]
    paragraphs = segment.split("\n\n")
    if len(paragraphs) > 1:
        result: list[str] = []
        current_parts: list[str] = []
        current_tokens = 0
        for para in paragraphs:
            stripped = para.strip()
            if not stripped:
                continue
            para_tokens = _estimate_tokens(stripped)
            if current_parts and current_tokens + para_tokens > max_tokens:
                chunk_text = "\n\n".join(current_parts)
                if _estimate_tokens(chunk_text) > max_tokens:
                    result.extend(_split_at_line(chunk_text, max_tokens))
                else:
                    result.append(chunk_text)
                current_parts = [stripped]
                current_tokens = para_tokens
            else:
                current_parts.append(stripped)
                current_tokens += para_tokens
        if current_parts:
            chunk_text = "\n\n".join(current_parts)
            if _estimate_tokens(chunk_text) > max_tokens:
                result.extend(_split_at_line(chunk_text, max_tokens))
            else:
                result.append(chunk_text)
        return [r for r in result if r.strip()]
    return _split_at_line(segment, max_tokens)


def _chunk_file(
    text: str,
    meta: dict[str, str],
    min_tokens: int,
    max_tokens: int,
) -> list[Chunk]:
    """Produce all Chunk objects for one cleaned-doc file."""
    chunked_at = datetime.now(tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    section_slug = meta["section_slug"]

    segments = _split_on_separator(text)
    segments = _merge_thin(segments, min_tokens)

    final_segments: list[str] = []
    for seg in segments:
        final_segments.extend(_split_thick(seg, max_tokens))

    chunks: list[Chunk] = []
    for idx, seg_text in enumerate(final_segments):
        chunk_id = f"{section_slug}-{idx:04d}"
        chunks.append(
            Chunk(
                chunk_id=chunk_id,
                filename=meta["filename"],
                chunk_index=idx,
                text=seg_text,
                token_estimate=_estimate_tokens(seg_text),
                symbol_name=meta["symbol_name"],
                version=meta["version"],
                source_url=meta["source_url"],
                content_type=meta["content_type"],
                section_slug=section_slug,
                chunked_at=chunked_at,
            )
        )
    return chunks


def _render_report(chunks: list[Chunk], skipped: int) -> str:
    """Return a plain-text size distribution report."""
    if not chunks:
        return "No chunks produced."

    token_estimates = [c.token_estimate for c in chunks]
    total = len(chunks)
    mn = min(token_estimates)
    mx = max(token_estimates)
    med = statistics.median(token_estimates)
    files_processed = len({c.filename for c in chunks})

    histogram: dict[str, int] = {
        "[0, 100)": 0,
        "[100, 300)": 0,
        "[300, 600)": 0,
        "[600, 800)": 0,
        "[800+)": 0,
    }
    for t in token_estimates:
        if t < 100:
            histogram["[0, 100)"] += 1
        elif t < 300:
            histogram["[100, 300)"] += 1
        elif t < 600:
            histogram["[300, 600)"] += 1
        elif t < 800:
            histogram["[600, 800)"] += 1
        else:
            histogram["[800+)"] += 1

    lines = [
        "Corpus Chunking — Blender API Documentation",
        "",
        f"Total chunks:     {total}",
        f"Files processed:  {files_processed}",
        f"Files skipped:    {skipped}",
        "",
        "Token distribution:",
        f"  Min:    {mn}",
        f"  Median: {med:.0f}",
        f"  Max:    {mx}",
        "",
        "Size histogram:",
    ]
    for bucket, count in histogram.items():
        bar = "#" * (count * 40 // total) if total else ""
        lines.append(f"  {bucket:<12}  {count:>5}  {bar}")

    return "\n".join(lines)


def main() -> None:
    """Parse arguments, chunk cleaned docs, write JSON, print report."""
    default_cleaned_docs = (
        Path(__file__).resolve().parent.parent.parent / "cleaned_docs"
    )
    default_metadata = (
        Path(__file__).resolve().parent.parent.parent / "enriched_metadata.json"
    )
    default_output = Path(__file__).resolve().parent.parent.parent / "chunks.json"

    parser = argparse.ArgumentParser(
        description="Split cleaned docs into embedding-ready chunks."
    )
    parser.add_argument(
        "--cleaned-docs",
        type=Path,
        default=default_cleaned_docs,
        metavar="PATH",
        help="directory of cleaned .txt files (default: %(default)s)",
    )
    parser.add_argument(
        "--metadata",
        type=Path,
        default=default_metadata,
        metavar="PATH",
        help="enriched metadata JSON file (default: %(default)s)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=default_output,
        metavar="PATH",
        help="write chunks JSON array to this file (default: %(default)s)",
    )
    parser.add_argument(
        "--min-tokens",
        type=int,
        default=50,
        metavar="INT",
        help="merge chunks below this token estimate (default: %(default)s)",
    )
    parser.add_argument(
        "--max-tokens",
        type=int,
        default=800,
        metavar="INT",
        help="split chunks above this token estimate (default: %(default)s)",
    )
    args = parser.parse_args()

    if not args.metadata.exists():
        print(f"error: metadata file not found: {args.metadata}", file=sys.stderr)
        sys.exit(1)
    try:
        meta_records: list[dict[str, str]] = json.loads(
            args.metadata.read_text(encoding="utf-8")
        )
    except json.JSONDecodeError as exc:
        print(f"error: invalid JSON in {args.metadata}: {exc}", file=sys.stderr)
        sys.exit(1)

    meta_by_file: dict[str, dict[str, str]] = {r["filename"]: r for r in meta_records}

    if not args.cleaned_docs.is_dir():
        print(
            f"error: cleaned-docs dir not found: {args.cleaned_docs}", file=sys.stderr
        )
        sys.exit(1)

    txt_files = sorted(args.cleaned_docs.glob("*.txt"))
    all_chunks: list[Chunk] = []
    skipped = 0

    for txt_path in txt_files:
        filename = txt_path.name
        if filename not in meta_by_file:
            print(f"warning: no metadata for {filename}, skipping", file=sys.stderr)
            skipped += 1
            continue
        meta = meta_by_file[filename]
        text = txt_path.read_text(encoding="utf-8")
        file_chunks = _chunk_file(text, meta, args.min_tokens, args.max_tokens)
        all_chunks.extend(file_chunks)

    records = [
        {
            "chunk_id": c.chunk_id,
            "filename": c.filename,
            "chunk_index": c.chunk_index,
            "text": c.text,
            "token_estimate": c.token_estimate,
            "symbol_name": c.symbol_name,
            "version": c.version,
            "source_url": c.source_url,
            "content_type": c.content_type,
            "section_slug": c.section_slug,
            "chunked_at": c.chunked_at,
        }
        for c in all_chunks
    ]
    args.output.write_text(json.dumps(records, indent=2) + "\n", encoding="utf-8")

    report = _render_report(all_chunks, skipped)
    print(report)

    if skipped:
        print(
            f"\nwarning: {skipped} file(s) skipped (missing metadata)", file=sys.stderr
        )
    print(f"\nChunks written to: {args.output}", file=sys.stderr)


if __name__ == "__main__":
    main()
