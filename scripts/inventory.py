"""Corpus inventory — scan scrapped_docs/ and produce a plain-text report.

Outputs one row per file showing version, module name, size, and word count.
Files whose names do not match the expected pattern or whose section slug is
unrecognised are listed separately under a Flagged section.
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

FILENAME_RE = re.compile(r"^blender-(?P<version>[\d.]+)-api-(?P<section>.+)\.txt$")

BLENDER_VERSION: str = "5.1"

KNOWN_SECTIONS: dict[str, str] = {
    "bmesh": "bmesh",
    "bpy-app": "bpy.app",
    "bpy-ops": "bpy.ops",
    "bpy-props": "bpy.props",
    "bpy-types": "bpy.types",
    "bpy-utils": "bpy.utils",
    "compositor-nodes": "Compositor Nodes",
    "geometry-nodes": "Geometry Nodes",
    "gpu": "gpu",
    "info": "Info / Manual",
    "mathutils": "mathutils",
    "nodes-all": "Nodes (all)",
    "shaders": "Shaders",
}


@dataclass
class FileEntry:
    """One inventory record for a single file in the corpus directory."""

    filename: str
    version: str | None
    module: str | None
    size_bytes: int
    word_count: int
    flagged: bool
    flag_reason: str


def _parse_filename(name: str) -> tuple[str | None, str | None]:
    """Return (version, section_slug) from a filename, or (None, None) on mismatch."""
    m = FILENAME_RE.match(name)
    if m is None:
        return None, None
    return m.group("version"), m.group("section")


def _count_words(path: Path) -> int:
    """Return approximate word count by splitting on whitespace."""
    text = path.read_text(encoding="utf-8", errors="replace")
    return len(text.split())


def _scan(docs_dir: Path) -> list[FileEntry]:
    """Return one FileEntry per .txt file found in docs_dir, sorted by filename."""
    entries: list[FileEntry] = []
    for path in sorted(docs_dir.glob("*.txt")):
        name = path.name
        size = path.stat().st_size
        words = _count_words(path)
        version, slug = _parse_filename(name)
        if version is None:
            entries.append(
                FileEntry(
                    filename=name,
                    version=None,
                    module=None,
                    size_bytes=size,
                    word_count=words,
                    flagged=True,
                    flag_reason="filename does not match expected pattern",
                )
            )
            continue
        if slug not in KNOWN_SECTIONS:
            entries.append(
                FileEntry(
                    filename=name,
                    version=version,
                    module=None,
                    size_bytes=size,
                    word_count=words,
                    flagged=True,
                    flag_reason=f"unrecognised section '{slug}'",
                )
            )
            continue
        entries.append(
            FileEntry(
                filename=name,
                version=version,
                module=KNOWN_SECTIONS[slug],
                size_bytes=size,
                word_count=words,
                flagged=False,
                flag_reason="",
            )
        )
    return entries


def _render(entries: list[FileEntry], docs_dir: Path, generated_at: str) -> str:
    """Build and return the full plain-text inventory report."""
    ok = [e for e in entries if not e.flagged]
    flagged = [e for e in entries if e.flagged]

    col_file = 50
    col_module = 22
    col_size = 10
    col_words = 10

    header = (
        f"{'FILE':<{col_file}}"
        f"{'MODULE':<{col_module}}"
        f"{'SIZE (KB)':>{col_size}}"
        f"{'WORDS':>{col_words}}"
    )
    sep = "-" * (col_file + col_module + col_size + col_words)

    rows: list[str] = []
    for e in ok:
        size_kb = e.size_bytes / 1024
        rows.append(
            f"{e.filename:<{col_file}}"
            f"{(e.module or ''):<{col_module}}"
            f"{size_kb:>{col_size}.1f}"
            f"{e.word_count:>{col_words},}"
        )

    total_files = len(entries)
    total_kb = sum(e.size_bytes for e in entries) / 1024
    total_words = sum(e.word_count for e in entries)

    flagged_header = (
        f"Flagged (ambiguous or unrecognised origin): {len(flagged)} file(s)"
    )
    if flagged:
        flagged_lines = "\n".join(f"  {e.filename}: {e.flag_reason}" for e in flagged)
    else:
        flagged_lines = "  (none)"

    lines = [
        "Corpus Inventory — Blender API Documentation",
        f"Generated: {generated_at}",
        f"Directory: {docs_dir.resolve()}",
        "",
        header,
        sep,
        *rows,
        "",
        flagged_header,
        flagged_lines,
        "",
        f"Totals: {total_files} file(s) | {total_kb:.1f} KB | ~{total_words:,} words",
    ]
    return "\n".join(lines)


def main() -> None:
    """Parse arguments, scan the corpus directory, and print or write the report."""
    default_docs = Path(__file__).resolve().parent.parent.parent / "scrapped_docs"

    parser = argparse.ArgumentParser(description="Generate a corpus inventory report.")
    parser.add_argument(
        "--docs-dir",
        type=Path,
        default=default_docs,
        metavar="PATH",
        help="directory containing .txt corpus files (default: %(default)s)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        metavar="PATH",
        help="write report to this file instead of stdout",
    )
    args = parser.parse_args()

    docs_dir: Path = args.docs_dir
    if not docs_dir.exists() or not docs_dir.is_dir():
        print(
            f"error: '{docs_dir}' does not exist or is not a directory", file=sys.stderr
        )
        sys.exit(1)

    generated_at = datetime.now(tz=UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
    entries = _scan(docs_dir)
    report = _render(entries, docs_dir, generated_at)

    if args.output is not None:
        args.output.write_text(report + "\n", encoding="utf-8")
    else:
        print(report)


if __name__ == "__main__":
    main()
