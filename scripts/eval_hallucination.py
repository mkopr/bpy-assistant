"""Check bpy.* symbol hallucinations in golden task reference scripts.

Parses each reference script statically, extracts dotted bpy.* references,
and looks each one up in introspected_chunks.json. Symbols in the bpy.ops,
bpy.types, bpy.props, and bpy.utils namespaces that are absent from the index
are reported as hallucinations.

Run via: uv run python scripts/eval_hallucination.py
Make target: make eval-hallucination
"""

from __future__ import annotations

import argparse
import ast
import dataclasses
import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import yaml

# Allow running as a script from the project root.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scripts.validate_golden import collect_task_files  # noqa: E402

_CHECKED_NAMESPACES: tuple[str, ...] = (
    "bpy.ops.",
    "bpy.types.",
    "bpy.props.",
    "bpy.utils.",
)


class IndexNotBuiltError(RuntimeError):
    """Raised when the symbol index file is absent."""


@dataclass(frozen=True)
class HallucinatedSymbol:
    symbol: str
    line: int
    task_id: str


@dataclass(frozen=True)
class ScriptVerdict:
    task_id: str
    status: Literal["clean", "hallucinated"]
    hallucinations: tuple[HallucinatedSymbol, ...]


def load_symbol_index(index_file: Path) -> frozenset[str]:
    """Load symbol names from introspected_chunks.json.

    Raises IndexNotBuiltError if the file does not exist.
    """
    if not index_file.exists():
        raise IndexNotBuiltError(
            f"Symbol index not found at {index_file}. "
            "Run 'make introspect' to build it."
        )
    with index_file.open(encoding="utf-8") as fh:
        entries: list[object] = json.load(fh)
    names: set[str] = set()
    for entry in entries:
        if isinstance(entry, dict) and "symbol_name" in entry:
            names.add(str(entry["symbol_name"]))
    return frozenset(names)


def _dotted_name(node: ast.expr) -> str | None:
    """Reconstruct a dotted attribute chain from an AST node."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        inner = _dotted_name(node.value)
        if inner is not None:
            return f"{inner}.{node.attr}"
        return None
    return None


def extract_bpy_refs(source: str) -> list[tuple[str, int]]:
    """Extract all dotted bpy.* references from Python source.

    Returns a list of (symbol, lineno) pairs sorted by line number.
    Interior nodes of attribute chains are excluded so only the longest
    prefix at each point of use is collected.
    """
    try:
        tree = ast.parse(source, mode="exec")
    except SyntaxError:
        print("WARNING: syntax error in source; skipping extraction", file=sys.stderr)
        return []

    interior: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            interior.add(id(node.value))

    results: list[tuple[str, int]] = []
    seen: set[tuple[str, int]] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and id(node) not in interior:
            name = _dotted_name(node)
            if name is not None and name.startswith("bpy."):
                key = (name, node.lineno)
                if key not in seen:
                    seen.add(key)
                    results.append(key)

    results.sort(key=lambda x: x[1])
    return results


def _should_check(symbol: str) -> bool:
    """Return True iff the symbol is in a namespace covered by introspection."""
    return any(symbol.startswith(ns) for ns in _CHECKED_NAMESPACES)


def check_script(
    task_id: str,
    source: str,
    symbol_index: frozenset[str],
) -> ScriptVerdict:
    """Return a ScriptVerdict for one script against the symbol index."""
    refs = extract_bpy_refs(source)
    hallucinations: list[HallucinatedSymbol] = []
    seen: set[tuple[str, int]] = set()
    for symbol, line in refs:
        if not _should_check(symbol):
            continue
        if symbol not in symbol_index:
            key = (symbol, line)
            if key not in seen:
                seen.add(key)
                hallucinations.append(
                    HallucinatedSymbol(symbol=symbol, line=line, task_id=task_id)
                )
    status: Literal["clean", "hallucinated"] = (
        "hallucinated" if hallucinations else "clean"
    )
    return ScriptVerdict(
        task_id=task_id,
        status=status,
        hallucinations=tuple(hallucinations),
    )


def _load_task_script(yaml_path: Path) -> tuple[str, str]:
    """Load (task_id, reference_script) from a golden task YAML file."""
    data: object = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{yaml_path.name}: root must be a mapping")
    task_id = data.get("id")
    reference_script = data.get("reference_script")
    if not task_id or not isinstance(task_id, str) or not task_id.strip():
        raise ValueError(f"{yaml_path.name}: missing or empty 'id' field")
    if (
        not reference_script
        or not isinstance(reference_script, str)
        or not reference_script.strip()
    ):
        raise ValueError(f"{yaml_path.name}: missing or empty 'reference_script' field")
    return task_id, reference_script


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Check bpy.* symbol hallucinations in golden task reference scripts."
        )
    )
    parser.add_argument(
        "--index-file",
        type=Path,
        default=Path("introspected_chunks.json"),
        help="Path to introspected_chunks.json (default: ./introspected_chunks.json)",
    )
    parser.add_argument(
        "--golden-dir",
        type=Path,
        default=Path("eval/golden"),
        help="Directory containing golden task YAML files (default: eval/golden)",
    )
    parser.add_argument(
        "--output-format",
        choices=["text", "json"],
        default="text",
        help="Output format: 'text' (default) or 'json'",
    )
    args = parser.parse_args(argv)

    try:
        symbol_index = load_symbol_index(args.index_file)
    except IndexNotBuiltError as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(2)

    if not args.golden_dir.exists():
        print(
            f"ERROR: golden task directory not found: {args.golden_dir}",
            file=sys.stderr,
        )
        sys.exit(2)

    task_files = collect_task_files(args.golden_dir)
    verdicts: list[ScriptVerdict] = []
    for yaml_path in task_files:
        try:
            task_id, source = _load_task_script(yaml_path)
        except ValueError as exc:
            print(f"WARNING: {exc}", file=sys.stderr)
            continue
        verdicts.append(check_script(task_id, source, symbol_index))

    if args.output_format == "json":
        print(json.dumps([dataclasses.asdict(v) for v in verdicts], indent=2))
    else:
        for verdict in verdicts:
            print(f"{verdict.task_id}: {verdict.status}")
            for h in verdict.hallucinations:
                print(f"  line {h.line}: {h.symbol}")

    clean_count = sum(1 for v in verdicts if v.status == "clean")
    total = len(verdicts)
    print(f"{clean_count}/{total} scripts clean")

    if clean_count < total:
        sys.exit(1)
    sys.exit(0)


if __name__ == "__main__":
    main()
