"""Outer orchestrator for live Blender API introspection.

Two-phase design
----------------
The inner script (_bpy_introspect_inner.py) runs inside a headless Blender
process and dumps raw entry dicts to a temp JSON file.  This script calls
Blender as a subprocess, reads that dump, formats each entry into the same
chunk schema used by chunk.py, and writes introspected_chunks.json.

Output file: introspected_chunks.json (parallel to chunks.json).  Never merged
into chunks.json here — merging is the responsibility of the vector-storage
step (US-18).
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.chunk import (  # noqa: E402
    Chunk,
    _estimate_tokens,
    _merge_thin,
    _split_thick,
)

_INNER_SCRIPT = Path(__file__).resolve().parent / "_bpy_introspect_inner.py"

_SECTION_SLUG: dict[str, str] = {
    "bpy.types": "introspect-bpy-types",
    "bpy.ops": "introspect-bpy-ops",
    "bpy.props": "introspect-bpy-props",
    "bpy.utils": "introspect-bpy-utils",
}

_SECTION_ORDER = ["bpy.types", "bpy.ops", "bpy.props", "bpy.utils"]


def _resolve_blender(blender_arg: str | None) -> Path | None:
    """Return the Blender executable path, or None if not found.

    Probe order: --blender arg → BLENDER_BIN env var → which blender →
    /usr/bin/blender → /usr/local/bin/blender.
    """
    if blender_arg:
        p = Path(blender_arg)
        return p if p.exists() else None

    env_val = os.environ.get("BLENDER_BIN")
    if env_val:
        p = Path(env_val)
        if p.exists():
            return p

    which_result = shutil.which("blender")
    if which_result:
        return Path(which_result)

    for candidate in (Path("/usr/bin/blender"), Path("/usr/local/bin/blender")):
        if candidate.exists():
            return candidate

    return None


def _format_type_entry(entry: dict[str, Any]) -> str:
    """Format a bpy.types raw entry into a human-readable text block."""
    name: str = entry["name"]
    doc = (entry.get("doc") or "").strip()
    props: list[dict[str, str]] = entry.get("properties", [])
    funcs: list[dict[str, Any]] = entry.get("functions", [])

    lines = [f"# bpy.types.{name}"]
    if doc:
        lines += ["", doc]

    if props:
        lines += ["", "Properties:"]
        for p in props:
            desc = p.get("description") or ""
            ptype = p.get("type") or ""
            desc_part = f" - {desc}" if desc else ""
            lines.append(f"  {p['name']}: {ptype}{desc_part}")

    if funcs:
        lines += ["", "Functions:"]
        for f in funcs:
            params: list[dict[str, str]] = f.get("parameters", [])
            param_str = ", ".join(p["name"] for p in params)
            desc = f.get("description") or ""
            desc_part = f" - {desc}" if desc else ""
            lines.append(f"  {f['name']}({param_str}){desc_part}")

    return "\n".join(lines)


def _format_op_entry(entry: dict[str, Any]) -> str:
    """Format a bpy.ops raw entry into a human-readable text block."""
    name: str = entry["name"]
    doc = (entry.get("doc") or "").strip()
    params: list[dict[str, str]] = entry.get("parameters", [])

    lines = [f"# bpy.ops.{name}"]
    if doc:
        lines += ["", doc]

    if params:
        lines += ["", "Parameters:"]
        for p in params:
            desc = p.get("description") or ""
            ptype = p.get("type") or ""
            desc_part = f" - {desc}" if desc else ""
            lines.append(f"  {p['name']}: {ptype}{desc_part}")

    return "\n".join(lines)


def _format_props_entry(entry: dict[str, Any]) -> str:
    """Format a bpy.props raw entry into a human-readable text block."""
    name: str = entry["name"]
    sig = entry.get("signature") or "()"
    doc = (entry.get("doc") or "").strip()

    lines = [f"# bpy.props.{name}", "", f"Signature: bpy.props.{name}{sig}"]
    if doc:
        lines += ["", doc]

    return "\n".join(lines)


def _format_utils_entry(entry: dict[str, Any]) -> str:
    """Format a bpy.utils raw entry into a human-readable text block."""
    name: str = entry["name"]
    sig = entry.get("signature") or "()"
    doc = (entry.get("doc") or "").strip()

    lines = [f"# bpy.utils.{name}", "", f"Signature: bpy.utils.{name}{sig}"]
    if doc:
        lines += ["", doc]

    return "\n".join(lines)


def _format_entry(entry: dict[str, Any]) -> str:
    section = entry.get("section", "")
    if section == "bpy.types":
        return _format_type_entry(entry)
    if section == "bpy.ops":
        return _format_op_entry(entry)
    if section == "bpy.props":
        return _format_props_entry(entry)
    if section == "bpy.utils":
        return _format_utils_entry(entry)
    return f"# {entry.get('name', 'unknown')}"


def _extract_symbol_name(text: str) -> str:
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("# "):
            return stripped[2:].strip()
    return ""


def _make_chunks(
    raw_entries: list[dict[str, Any]],
    min_tokens: int,
    max_tokens: int,
    timestamp: str,
) -> list[Chunk]:
    """Format raw entries and apply merge/split logic to produce Chunks."""
    by_section: dict[str, list[dict[str, Any]]] = {s: [] for s in _SECTION_ORDER}
    for entry in raw_entries:
        section = entry.get("section", "")
        if section in by_section:
            by_section[section].append(entry)

    all_chunks: list[Chunk] = []

    for section in _SECTION_ORDER:
        entries = by_section[section]
        if not entries:
            continue
        section_slug = _SECTION_SLUG[section]
        version: str = entries[0].get("version", "")

        texts = [_format_entry(e) for e in entries]
        texts = _merge_thin(texts, min_tokens)

        final_texts: list[str] = []
        for text in texts:
            final_texts.extend(_split_thick(text, max_tokens))

        for idx, text in enumerate(final_texts):
            all_chunks.append(
                Chunk(
                    chunk_id=f"{section_slug}-{idx:04d}",
                    filename="live_introspection",
                    chunk_index=idx,
                    text=text,
                    token_estimate=_estimate_tokens(text),
                    symbol_name=_extract_symbol_name(text),
                    version=version,
                    source_url="",
                    content_type="api_reference",
                    section_slug=section_slug,
                    chunked_at=timestamp,
                )
            )

    return all_chunks


def _render_report(chunks: list[Chunk], version: str, output_path: Path) -> str:
    """Return a plain-text introspection coverage report."""
    if not chunks:
        return f"Live API Introspection — Blender {version}\n\nNo entries produced."

    total = len(chunks)
    section_counts: dict[str, int] = {}
    for c in chunks:
        section_counts[c.section_slug] = section_counts.get(c.section_slug, 0) + 1

    token_estimates = [c.token_estimate for c in chunks]
    mn = min(token_estimates)
    mx = max(token_estimates)
    med = statistics.median(token_estimates)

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

    slug_order = [
        "introspect-bpy-types",
        "introspect-bpy-ops",
        "introspect-bpy-props",
        "introspect-bpy-utils",
    ]

    lines = [
        f"Live API Introspection — Blender {version}",
        "",
        f"Total introspected entries: {total}",
        "Entries by section:",
    ]
    for slug in slug_order:
        count = section_counts.get(slug, 0)
        lines.append(f"  {slug:<30}  {count}")

    lines += [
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

    lines += ["", f"Output written to: {output_path}"]

    return "\n".join(lines)


def main() -> None:
    default_output = (
        Path(__file__).resolve().parent.parent.parent / "introspected_chunks.json"
    )

    parser = argparse.ArgumentParser(
        description=(
            "Run live Blender API introspection; write introspected_chunks.json."
        )
    )
    parser.add_argument(
        "--blender",
        default=None,
        metavar="PATH",
        help="path to Blender executable (default: $BLENDER_BIN or auto-detect)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=default_output,
        metavar="PATH",
        help="write introspected chunks JSON to this file (default: %(default)s)",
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

    blender = _resolve_blender(args.blender)
    if blender is None:
        env_display = os.environ.get("BLENDER_BIN", "not set")
        probed = "\n".join(
            [
                "  --blender arg: "
                + ("not provided" if args.blender is None else args.blender),
                f"  BLENDER_BIN env var: {env_display}",
                "  PATH (which blender): not found",
                "  /usr/bin/blender: not found",
                "  /usr/local/bin/blender: not found",
            ]
        )
        print(
            f"error: Blender executable not found.\nProbed:\n{probed}\n"
            "Set BLENDER_BIN=/path/to/blender and retry.",
            file=sys.stderr,
        )
        sys.exit(1)

    with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as tmp:
        tmp_path = Path(tmp.name)

    try:
        result = subprocess.run(
            [
                str(blender),
                "--background",
                "--python",
                str(_INNER_SCRIPT),
                "--",
                str(tmp_path),
            ],
            capture_output=True,
            text=True,
            timeout=120,
        )
        if result.returncode != 0:
            print(result.stderr, file=sys.stderr)
            sys.exit(1)

        ok_line = next(
            (ln for ln in result.stdout.splitlines() if ln.startswith("INTROSPECT_OK")),
            "",
        )
        if not ok_line:
            print(
                "error: INTROSPECT_OK line missing from Blender output.\n"
                + result.stdout,
                file=sys.stderr,
            )
            sys.exit(1)

        _, _n, version = ok_line.split(None, 2)
        version = version.strip()

        raw_entries: list[dict[str, Any]] = json.loads(
            tmp_path.read_text(encoding="utf-8")
        )
    finally:
        tmp_path.unlink(missing_ok=True)

    timestamp = datetime.now(tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    chunks = _make_chunks(raw_entries, args.min_tokens, args.max_tokens, timestamp)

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
        for c in chunks
    ]
    args.output.write_text(json.dumps(records, indent=2) + "\n", encoding="utf-8")

    report = _render_report(chunks, version, args.output)
    print(report)


if __name__ == "__main__":
    main()
