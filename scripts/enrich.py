"""Corpus enrichment — extend classification records with symbol names and source URLs.

Enrichment rules
----------------
Each classification record from classifications.json is extended with two
derived fields:

symbol_name
    The dotted Python symbol name that most closely identifies the section.
    Derived from SECTION_SYMBOL_NAMES by direct slug lookup.  No inference.

source_url
    A versioned, stable URL pointing to the relevant page in the Blender API
    docs.  Constructed as:
        https://docs.blender.org/api/{version}/{url_path}.html
    where url_path comes from SECTION_URL_PATHS and version is taken verbatim
    from the filename.  Using the explicit version (e.g. "5.1") rather than
    the "current" alias ensures citations remain stable after a Blender upgrade.

Validation
----------
All four required fields (symbol_name, version, source_url, content_type) must
be non-None and non-empty.  Entries that fail validation are flagged and written
to the rejection report but are NOT written to enriched_metadata.json.  This
follows the "fail fast at ingestion" principle: downstream vector stores do not
validate metadata on insert, so bad records must be caught here.

Section-to-symbol mappings
--------------------------
    bmesh               -> bmesh
    bpy-app             -> bpy.app
    bpy-ops             -> bpy.ops
    bpy-props           -> bpy.props
    bpy-types           -> bpy.types
    bpy-utils           -> bpy.utils
    compositor-nodes    -> bpy.types.Node
    geometry-nodes      -> bpy.types.Node
    gpu                 -> gpu
    info                -> bpy
    mathutils           -> mathutils
    nodes-all           -> bpy.types.Node
    shaders             -> gpu.types.GPUShader
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

BASE_DOCS_URL = "https://docs.blender.org/api"

SECTION_SYMBOL_NAMES: dict[str, str] = {
    "bmesh": "bmesh",
    "bpy-app": "bpy.app",
    "bpy-ops": "bpy.ops",
    "bpy-props": "bpy.props",
    "bpy-types": "bpy.types",
    "bpy-utils": "bpy.utils",
    "compositor-nodes": "bpy.types.Node",
    "geometry-nodes": "bpy.types.Node",
    "gpu": "gpu",
    "info": "bpy",
    "mathutils": "mathutils",
    "nodes-all": "bpy.types.Node",
    "shaders": "gpu.types.GPUShader",
}

SECTION_URL_PATHS: dict[str, str] = {
    "bmesh": "bmesh",
    "bpy-app": "bpy.app",
    "bpy-ops": "bpy.ops",
    "bpy-props": "bpy.props",
    "bpy-types": "bpy.types",
    "bpy-utils": "bpy.utils",
    "compositor-nodes": "compositor_nodes",
    "geometry-nodes": "geometry_nodes",
    "gpu": "gpu",
    "info": "info_quickstart",
    "mathutils": "mathutils",
    "nodes-all": "index",
    "shaders": "gpu",
}

_URL_RE = re.compile(r"^https://")


@dataclass
class EnrichedEntry:
    """One enriched metadata record for a single classified corpus file."""

    filename: str
    symbol_name: str | None
    version: str | None
    source_url: str | None
    content_type: str | None
    section_slug: str | None
    enriched_at: str
    flagged: bool
    flag_reason: str


def _derive_symbol_name(section_slug: str) -> str | None:
    """Return dotted symbol name from SECTION_SYMBOL_NAMES, or None for unknown."""
    return SECTION_SYMBOL_NAMES.get(section_slug)


def _build_source_url(version: str, section_slug: str) -> str | None:
    """Return versioned docs URL, or None for unknown slugs."""
    url_path = SECTION_URL_PATHS.get(section_slug)
    if url_path is None:
        return None
    return f"{BASE_DOCS_URL}/{version}/{url_path}.html"


def _validate_entry(entry: EnrichedEntry) -> tuple[bool, str]:
    """Check all four required fields are present and non-empty.

    Returns (True, "") on pass or (False, reason) on failure.
    Does not make HTTP requests; URL validity is checked with a regex.
    """
    if not entry.symbol_name:
        return False, "missing required field: symbol_name"
    if not entry.version:
        return False, "missing required field: version"
    if not entry.source_url or not _URL_RE.match(entry.source_url):
        return False, "missing required field: source_url"
    if not entry.content_type:
        return False, "missing required field: content_type"
    return True, ""


def _load_classifications(path: Path) -> list[dict[str, object]]:
    """Read classifications.json and return parsed list. Raises on missing/invalid."""
    if not path.exists():
        raise FileNotFoundError(f"classifications file not found: {path}")
    text = path.read_text(encoding="utf-8")
    data = json.loads(text)
    if not isinstance(data, list):
        raise ValueError(f"expected JSON array in {path}, got {type(data).__name__}")
    return data  # type: ignore[return-value]


def _enrich_all(classifications: list[dict[str, object]]) -> list[EnrichedEntry]:
    """Enrich every classification record; flag entries that fail validation."""
    enriched_at = datetime.now(tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    entries: list[EnrichedEntry] = []
    for record in classifications:
        filename = str(record.get("filename") or "")
        version = record.get("version")
        section_slug = record.get("section_slug")
        content_type = record.get("content_type")

        version_str = str(version) if version is not None else None
        slug_str = str(section_slug) if section_slug is not None else None

        symbol_name = _derive_symbol_name(slug_str) if slug_str else None
        source_url = (
            _build_source_url(version_str, slug_str)
            if version_str and slug_str
            else None
        )

        entry = EnrichedEntry(
            filename=filename,
            symbol_name=symbol_name,
            version=version_str,
            source_url=source_url,
            content_type=str(content_type) if content_type is not None else None,
            section_slug=slug_str,
            enriched_at=enriched_at,
            flagged=False,
            flag_reason="",
        )

        ok, reason = _validate_entry(entry)
        if not ok:
            entry.flagged = True
            entry.flag_reason = reason

        entries.append(entry)
    return entries


def _write_json(entries: list[EnrichedEntry], output_path: Path) -> None:
    """Serialise only accepted (non-flagged) entries to JSON at output_path."""
    records = [
        {
            "filename": e.filename,
            "symbol_name": e.symbol_name,
            "version": e.version,
            "source_url": e.source_url,
            "content_type": e.content_type,
            "section_slug": e.section_slug,
            "enriched_at": e.enriched_at,
        }
        for e in entries
        if not e.flagged
    ]
    output_path.write_text(json.dumps(records, indent=2) + "\n", encoding="utf-8")


def _render(entries: list[EnrichedEntry]) -> str:
    """Build and return the plain-text validation report."""
    accepted = [e for e in entries if not e.flagged]
    rejected = [e for e in entries if e.flagged]

    col_file = 45
    col_symbol = 20
    col_ver = 5
    col_type = 14

    header = (
        f"{'FILE':<{col_file}}"
        f"{'SYMBOL':<{col_symbol}}"
        f"{'VER':<{col_ver}}"
        f"{'TYPE':<{col_type}}"
        f"STATUS"
    )
    sep = "-" * (col_file + col_symbol + col_ver + col_type + len("STATUS"))

    rows: list[str] = []
    for e in entries:
        fname = e.filename[:col_file] if len(e.filename) > col_file else e.filename
        status = "REJECTED" if e.flagged else "ok"
        rows.append(
            f"{fname:<{col_file}}"
            f"{(e.symbol_name or ''):<{col_symbol}}"
            f"{(e.version or ''):<{col_ver}}"
            f"{(e.content_type or ''):<{col_type}}"
            f"{status}"
        )

    rejected_section = "Rejected entries:\n"
    if rejected:
        rejected_section += "\n".join(
            f"  {e.filename}: {e.flag_reason}" for e in rejected
        )
    else:
        rejected_section += "  (none)"

    lines = [
        "Corpus Enrichment — Blender API Documentation",
        "",
        header,
        sep,
        *rows,
        "",
        f"Accepted: {len(accepted)}  Rejected: {len(rejected)}",
        "",
        rejected_section,
    ]
    return "\n".join(lines)


def main() -> None:
    """Parse arguments, enrich classifications, write JSON, print report."""
    default_classifications = (
        Path(__file__).resolve().parent.parent.parent / "classifications.json"
    )
    default_output = (
        Path(__file__).resolve().parent.parent.parent / "enriched_metadata.json"
    )

    parser = argparse.ArgumentParser(
        description="Enrich classifications.json with symbol names and source URLs."
    )
    parser.add_argument(
        "--classifications",
        type=Path,
        default=default_classifications,
        metavar="PATH",
        help="input classifications JSON file (default: %(default)s)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=default_output,
        metavar="PATH",
        help="write enriched metadata to this JSON file (default: %(default)s)",
    )
    args = parser.parse_args()

    classifications = _load_classifications(args.classifications)
    entries = _enrich_all(classifications)
    _write_json(entries, args.output)

    report = _render(entries)
    print(report)

    rejected = [e for e in entries if e.flagged]
    if rejected:
        print(
            f"\nerror: {len(rejected)} entry/entries failed validation", file=sys.stderr
        )
        for e in rejected:
            print(f"  {e.filename}: {e.flag_reason}", file=sys.stderr)
        sys.exit(1)

    print(f"\nEnriched metadata written to: {args.output}", file=sys.stderr)


if __name__ == "__main__":
    main()
