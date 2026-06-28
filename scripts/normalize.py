"""Raw content normalization — clean scrapped_docs/ and write to cleaned_docs/.

Removes the fixed scraper header and shared intro boilerplate from every file.
Collapses excessive blank-line runs. Original files are never modified.
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path

_HEADER_RE = re.compile(r"\A={80}\n[^\n]+\nGenerated:[^\n]*\nSource:[^\n]*\n={80}\n\n")
_INTRO_TITLE_RE = re.compile(r"Blender \d+\.\d+ Python API Documentation")

_BOILERPLATE_SECTION_TITLES: frozenset[str] = frozenset(
    {
        "",
        "Quickstart",
        "API Overview",
        "API Reference Usage",
        "Best Practice",
        "Tips and Tricks",
        "Gotchas",
        "Troubleshooting Errors & Crashes",
        "Python Threads are Not Supported",
        "Internal Data & Their Python Objects",
        "Using Operators",
        "Modes and Mesh Access",
        "Bones & Armatures",
        "File Paths & String Encoding",
        "Advanced",
        "Blender as a Python Module",
        "Change Log",
        "Contribute Documentation",
        "Context Access (bpy.context)",
        "Data Access (bpy.data)",
        "Message Bus (bpy.msgbus)",
        "Operators (bpy.ops)",
    }
)


@dataclass
class NormalizeResult:
    """One normalization record for a single corpus file."""

    filename: str
    lines_before: int
    lines_after: int
    header_removed: bool
    boilerplate_lines_removed: int
    blank_lines_collapsed: int
    written: bool


def _strip_header(text: str) -> tuple[str, bool]:
    """Remove the 6-line scraper header from the start of text. Idempotent."""
    result, n = re.subn(_HEADER_RE, "", text, count=1)
    return result, n > 0


def _has_intro_boilerplate(text: str) -> bool:
    """Return True if text begins with the shared intro boilerplate."""
    sep = "=" * 80
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if line == sep and i + 1 < len(lines):
            return bool(_INTRO_TITLE_RE.match(lines[i + 1]))
    return False


def _find_boilerplate_end(lines: list[str]) -> int:
    """Return the index of the first separator whose title is not boilerplate.

    Returns len(lines) if every separator title is in _BOILERPLATE_SECTION_TITLES.
    """
    sep = "=" * 80
    for i, line in enumerate(lines):
        if line == sep and i + 1 < len(lines):
            title = lines[i + 1]
            if title not in _BOILERPLATE_SECTION_TITLES and not _INTRO_TITLE_RE.match(
                title
            ):
                return i
    return len(lines)


def _strip_intro_boilerplate(text: str) -> tuple[str, int]:
    """Remove shared intro boilerplate if present. Idempotent."""
    if not _has_intro_boilerplate(text):
        return text, 0
    lines = text.splitlines()
    end_idx = _find_boilerplate_end(lines)
    if end_idx == len(lines):
        return text, 0
    sliced = "\n".join(lines[end_idx:])
    return sliced, end_idx


def _collapse_blank_lines(text: str) -> tuple[str, int]:
    """Cap consecutive blank-line runs to at most 2. Idempotent."""
    removed = sum(len(m) - 3 for m in re.findall(r"\n{4,}", text))
    result = re.sub(r"\n{4,}", "\n\n\n", text)
    return result, removed


def _normalize_text(text: str) -> tuple[str, bool, int, int]:
    """Apply header strip, boilerplate strip, and blank collapse in order."""
    text, header_removed = _strip_header(text)
    text, boilerplate_lines_removed = _strip_intro_boilerplate(text)
    text, blank_lines_collapsed = _collapse_blank_lines(text)
    return text, header_removed, boilerplate_lines_removed, blank_lines_collapsed


def _write_output(content: str, out_path: Path) -> bool:
    """Write content to out_path. Skip if file already has identical content."""
    if out_path.exists() and out_path.read_text(encoding="utf-8") == content:
        return False
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(content, encoding="utf-8")
    return True


def _scan(docs_dir: Path, out_dir: Path) -> list[NormalizeResult]:
    """Normalize every .txt file in docs_dir and write results to out_dir."""
    results: list[NormalizeResult] = []
    for path in sorted(docs_dir.glob("*.txt")):
        text = path.read_text(encoding="utf-8")
        lines_before = len(text.splitlines())
        cleaned, header_removed, boilerplate_removed, blank_collapsed = _normalize_text(
            text
        )
        lines_after = len(cleaned.splitlines())
        written = _write_output(cleaned, out_dir / path.name)
        results.append(
            NormalizeResult(
                filename=path.name,
                lines_before=lines_before,
                lines_after=lines_after,
                header_removed=header_removed,
                boilerplate_lines_removed=boilerplate_removed,
                blank_lines_collapsed=blank_collapsed,
                written=written,
            )
        )
    return results


def _render(results: list[NormalizeResult], docs_dir: Path, out_dir: Path) -> str:
    """Build and return the full plain-text normalization report."""
    col_file = 40
    col_before = 8
    col_after = 8
    col_hdr = 5
    col_blpl = 7
    col_blank = 7
    col_status = 9
    total_width = (
        col_file + col_before + col_after + col_hdr + col_blpl + col_blank + col_status
    )

    header = (
        f"{'FILE':<{col_file}}"
        f"{'BEFORE':>{col_before}}"
        f"{'AFTER':>{col_after}}"
        f"{'HDR':>{col_hdr}}"
        f"{'BLPL':>{col_blpl}}"
        f"{'BLANK':>{col_blank}}"
        f"{'STATUS':>{col_status}}"
    )
    sep = "-" * total_width

    rows: list[str] = []
    for r in results:
        status = "written" if r.written else "skipped"
        hdr = "Y" if r.header_removed else "N"
        rows.append(
            f"{r.filename:<{col_file}}"
            f"{r.lines_before:>{col_before},}"
            f"{r.lines_after:>{col_after},}"
            f"{hdr:>{col_hdr}}"
            f"{r.boilerplate_lines_removed:>{col_blpl},}"
            f"{r.blank_lines_collapsed:>{col_blank},}"
            f"{status:>{col_status}}"
        )

    files_written = sum(1 for r in results if r.written)
    headers_removed = sum(1 for r in results if r.header_removed)
    boilerplate_stripped = sum(1 for r in results if r.boilerplate_lines_removed > 0)
    lines_removed = sum(r.lines_before - r.lines_after for r in results)

    footer = (
        f"Files written: {files_written}"
        f" | Header removed: {headers_removed}"
        f" | Boilerplate stripped: {boilerplate_stripped}"
        f" | Lines removed: {lines_removed:,}"
    )

    lines = [
        "Corpus Normalization — Blender API Documentation",
        f"Source: {docs_dir.resolve()}",
        f"Output: {out_dir.resolve()}",
        "",
        header,
        sep,
        *rows,
        "",
        footer,
    ]
    return "\n".join(lines)


def main() -> None:
    """Parse arguments, normalize the corpus, and print the report."""
    default_docs = Path(__file__).resolve().parent.parent.parent / "scrapped_docs"
    default_out = Path(__file__).resolve().parent.parent.parent / "cleaned_docs"

    parser = argparse.ArgumentParser(description="Normalize corpus files.")
    parser.add_argument(
        "--docs-dir",
        type=Path,
        default=default_docs,
        metavar="PATH",
        help="directory containing raw .txt corpus files (default: %(default)s)",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=default_out,
        metavar="PATH",
        help="directory to write cleaned files to (default: %(default)s)",
    )
    args = parser.parse_args()

    docs_dir: Path = args.docs_dir
    if not docs_dir.exists() or not docs_dir.is_dir():
        print(
            f"error: '{docs_dir}' does not exist or is not a directory",
            file=sys.stderr,
        )
        sys.exit(1)

    results = _scan(docs_dir, args.out_dir)
    print(_render(results, docs_dir, args.out_dir))


if __name__ == "__main__":
    main()
