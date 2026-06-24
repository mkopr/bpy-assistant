"""Corpus classification — assign a content type to each cleaned doc file.

Content type definitions
------------------------
api_reference
    Formal descriptions of Python classes, functions, properties, operators, and
    their parameters, return types, and type signatures.  Entries are looked up,
    not read sequentially.  Dominant signal: lines with parameter lists, type
    annotations, ``Returns:``, and class/function headings.

conceptual
    Explanatory prose covering system design, mental models, gotchas, and usage
    patterns written as narrative text.  Dominant signal: paragraph prose with no
    parameter lists; section headings like "How X works", "Best practice", "Why".

usage_example
    Code-centric content: scripts, recipes, tutorials that show how to accomplish
    a task end to end.  Dominant signal: code blocks (``>>>`` or indented blocks)
    making up the majority of content; imperative narrative guiding the reader
    through a task.

Classification rules for this corpus
--------------------------------------
All 13 files are classified by primary rule: section-slug mapping.  This is
deterministic, version-stable, and fully auditable.  No ML inference is needed
for a 13-file corpus.

    bmesh              -> api_reference
    bpy-app            -> api_reference
    bpy-ops            -> api_reference
    bpy-props          -> api_reference
    bpy-types          -> api_reference
    bpy-utils          -> api_reference
    compositor-nodes   -> api_reference
    geometry-nodes     -> api_reference
    gpu                -> api_reference
    info               -> conceptual
    mathutils          -> api_reference
    nodes-all          -> api_reference
    shaders            -> api_reference

Result: 12 files api_reference, 1 file conceptual, 0 files usage_example.
usage_example is reserved for future tutorial or cookbook content.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.inventory import _parse_filename  # noqa: E402

CONTENT_TYPES: list[str] = ["api_reference", "conceptual", "usage_example"]

SECTION_CONTENT_TYPES: dict[str, str] = {
    "bmesh": "api_reference",
    "bpy-app": "api_reference",
    "bpy-ops": "api_reference",
    "bpy-props": "api_reference",
    "bpy-types": "api_reference",
    "bpy-utils": "api_reference",
    "compositor-nodes": "api_reference",
    "geometry-nodes": "api_reference",
    "gpu": "api_reference",
    "info": "conceptual",
    "mathutils": "api_reference",
    "nodes-all": "api_reference",
    "shaders": "api_reference",
}


@dataclass
class ClassificationEntry:
    """One classification record for a single file in the corpus directory."""

    filename: str
    version: str | None
    section_slug: str | None
    content_type: str | None
    rule_applied: str
    classified_at: str
    flagged: bool
    flag_reason: str


def _classify(slug: str) -> tuple[str, str]:
    """Return (content_type, rule_applied). Raise ValueError for unknown slug."""
    if slug not in SECTION_CONTENT_TYPES:
        raise ValueError(f"unknown section slug: '{slug}'")
    return SECTION_CONTENT_TYPES[slug], "section_slug_mapping"


def _scan(docs_dir: Path) -> list[ClassificationEntry]:
    """Return one ClassificationEntry per .txt file in docs_dir, sorted by filename."""
    classified_at = datetime.now(tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    entries: list[ClassificationEntry] = []
    for path in sorted(docs_dir.glob("*.txt")):
        name = path.name
        version, slug = _parse_filename(name)
        if version is None or slug is None:
            entries.append(
                ClassificationEntry(
                    filename=name,
                    version=None,
                    section_slug=None,
                    content_type=None,
                    rule_applied="",
                    classified_at=classified_at,
                    flagged=True,
                    flag_reason="filename does not match expected pattern",
                )
            )
            continue
        try:
            content_type, rule_applied = _classify(slug)
        except ValueError:
            entries.append(
                ClassificationEntry(
                    filename=name,
                    version=version,
                    section_slug=slug,
                    content_type=None,
                    rule_applied="",
                    classified_at=classified_at,
                    flagged=True,
                    flag_reason=f"unrecognised section '{slug}'",
                )
            )
            continue
        entries.append(
            ClassificationEntry(
                filename=name,
                version=version,
                section_slug=slug,
                content_type=content_type,
                rule_applied=rule_applied,
                classified_at=classified_at,
                flagged=False,
                flag_reason="",
            )
        )
    return entries


def _write_json(entries: list[ClassificationEntry], out_path: Path) -> None:
    """Serialize non-flagged entries to a JSON array at out_path."""
    records = [
        {
            "filename": e.filename,
            "version": e.version,
            "section_slug": e.section_slug,
            "content_type": e.content_type,
            "rule_applied": e.rule_applied,
            "classified_at": e.classified_at,
        }
        for e in entries
        if not e.flagged
    ]
    out_path.write_text(json.dumps(records, indent=2) + "\n", encoding="utf-8")


def _render(entries: list[ClassificationEntry], docs_dir: Path) -> str:
    """Build and return the full plain-text classification report."""
    ok = [e for e in entries if not e.flagged]
    flagged = [e for e in entries if e.flagged]

    col_file = 50
    col_type = 20
    col_rule = 25

    header = (
        f"{'FILE':<{col_file}}"
        f"{'TYPE':<{col_type}}"
        f"{'RULE':<{col_rule}}"
    )
    sep = "-" * (col_file + col_type + col_rule)

    rows: list[str] = []
    for e in ok:
        rows.append(
            f"{e.filename:<{col_file}}"
            f"{(e.content_type or ''):<{col_type}}"
            f"{e.rule_applied:<{col_rule}}"
        )

    type_counts: dict[str, int] = {}
    for e in ok:
        ct = e.content_type or "unknown"
        type_counts[ct] = type_counts.get(ct, 0) + 1
    type_summary = ", ".join(
        f"{count} {ct}" for ct, count in sorted(type_counts.items())
    )

    flagged_header = f"Flagged (unclassified): {len(flagged)} file(s)"
    flagged_lines = (
        "\n".join(f"  {e.filename}: {e.flag_reason}" for e in flagged)
        if flagged
        else "  (none)"
    )

    lines = [
        "Corpus Classification — Blender API Documentation",
        f"Directory: {docs_dir.resolve()}",
        "",
        header,
        sep,
        *rows,
        "",
        flagged_header,
        flagged_lines,
        "",
        f"Totals: {len(entries)} file(s) | {type_summary}",
    ]
    return "\n".join(lines)


def main() -> None:
    """Parse arguments, classify corpus files, print report, and write JSON output."""
    default_docs = Path(__file__).resolve().parent.parent.parent / "cleaned_docs"

    parser = argparse.ArgumentParser(
        description="Classify corpus files by content type."
    )
    parser.add_argument(
        "--docs-dir",
        type=Path,
        default=default_docs,
        metavar="PATH",
        help="directory containing cleaned .txt corpus files (default: %(default)s)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        metavar="PATH",
        help="write classification results to this JSON file",
    )
    args = parser.parse_args()

    docs_dir: Path = args.docs_dir
    if not docs_dir.exists() or not docs_dir.is_dir():
        print(
            f"error: '{docs_dir}' does not exist or is not a directory", file=sys.stderr
        )
        sys.exit(1)

    entries = _scan(docs_dir)
    report = _render(entries, docs_dir)
    print(report)

    if args.output is not None:
        _write_json(entries, args.output)
        print(f"\nClassifications written to: {args.output}", file=sys.stderr)

    flagged = [e for e in entries if e.flagged]
    if flagged:
        print(
            f"\nerror: {len(flagged)} file(s) could not be classified", file=sys.stderr
        )
        for e in flagged:
            print(f"  {e.filename}: {e.flag_reason}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
