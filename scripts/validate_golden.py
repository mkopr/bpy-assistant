"""Validate all golden task YAML files in eval/golden/.

Run via: uv run python scripts/validate_golden.py
Make target: make eval-golden-check

Importable: validate_task_file and collect_task_files are used by unit tests
without executing main().
"""

from __future__ import annotations

import sys
from pathlib import Path

import yaml

REQUIRED_FIELDS: frozenset[str] = frozenset(
    {
        "id",
        "title",
        "difficulty",
        "blender_version",
        "bpy_symbols",
        "steps",
        "assertions",
        "reference_script",
    }
)

VALID_DIFFICULTIES: frozenset[str] = frozenset({"simple", "medium", "complex"})

REQUIRED_ASSERTION_FIELDS: frozenset[str] = frozenset(
    {"step", "description", "expression"}
)


def validate_task_file(path: Path) -> list[str]:
    """Return a list of error strings for one task YAML file; empty list means valid."""
    errors: list[str] = []
    filename = path.name

    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        return [f"{filename}: YAML parse error: {exc}"]

    if not isinstance(raw, dict):
        return [f"{filename}: YAML parse error: root must be a mapping"]

    data: dict[str, object] = raw

    for field in sorted(REQUIRED_FIELDS):
        if field not in data:
            errors.append(f"{filename}: missing field '{field}'")

    difficulty = data.get("difficulty")
    if difficulty is not None and difficulty not in VALID_DIFFICULTIES:
        errors.append(f"{filename}: invalid difficulty '{difficulty}'")

    bpy_symbols = data.get("bpy_symbols")
    if bpy_symbols is not None:
        if not isinstance(bpy_symbols, list) or len(bpy_symbols) == 0:
            errors.append(f"{filename}: bpy_symbols must be a non-empty list")

    steps = data.get("steps")
    if steps is not None:
        if not isinstance(steps, list) or len(steps) == 0:
            errors.append(f"{filename}: steps must be a non-empty list")

    assertions = data.get("assertions")
    if assertions is not None:
        if not isinstance(assertions, list) or len(assertions) == 0:
            errors.append(f"{filename}: assertions must be a non-empty list")
        elif isinstance(assertions, list):
            for i, assertion in enumerate(assertions):
                if isinstance(assertion, dict):
                    for field in sorted(REQUIRED_ASSERTION_FIELDS):
                        if field not in assertion:
                            errors.append(
                                f"{filename}: assertion[{i}] missing '{field}'"
                            )
                else:
                    errors.append(f"{filename}: assertion[{i}] must be a mapping")

    reference_script = data.get("reference_script")
    if reference_script is not None:
        if not isinstance(reference_script, str) or not reference_script.strip():
            errors.append(f"{filename}: reference_script must be a non-empty string")

    return errors


def collect_task_files(golden_dir: Path) -> list[Path]:
    """Return sorted list of .yaml files in golden_dir (non-recursive)."""
    return sorted(p for p in golden_dir.iterdir() if p.suffix == ".yaml")


def main() -> None:
    golden_dir = Path("eval/golden")
    if not golden_dir.exists():
        print(f"ERROR: {golden_dir} does not exist")
        sys.exit(1)
    task_files = collect_task_files(golden_dir)
    if not task_files:
        print(f"ERROR: no .yaml files found in {golden_dir}")
        sys.exit(1)
    all_errors: list[str] = []
    for path in task_files:
        all_errors.extend(validate_task_file(path))
    if all_errors:
        print(f"FAIL: {len(all_errors)} error(s) across {len(task_files)} file(s):")
        for err in all_errors:
            print(f"  {err}")
        sys.exit(1)
    print(f"OK: {len(task_files)} task(s) validated")
    sys.exit(0)


if __name__ == "__main__":
    main()
