"""Run reference scripts from the golden task set in headless Blender; write structured
pass/fail/error results to eval/results/.

Run via: uv run python scripts/eval_run.py
Make target: make eval-run
"""

from __future__ import annotations

import argparse
import dataclasses
import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import yaml

# Allow running as a script from the project root (scripts/ is not a package).
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scripts.validate_golden import collect_task_files  # noqa: E402

GOLDEN_DIR = Path("eval/golden")
RESULTS_DIR = Path("eval/results")
DEFAULT_TIMEOUT = 60


@dataclass
class TaskResult:
    task_id: str
    title: str
    difficulty: str
    status: Literal["pass", "fail", "error"]
    duration_ms: float
    exit_code: int | None
    stdout: str
    stderr: str
    exception_message: str | None
    assertions: list[dict[str, Any]] = field(default_factory=list)


def resolve_blender() -> Path | None:
    """Return Blender executable path.

    Uses the same probe order as app/mcp/blender.py.
    """
    env_val = os.environ.get("BLENDER_BIN")
    if env_val:
        p = Path(env_val)
        if p.exists():
            return p

    which_result = shutil.which("blender")
    if which_result is not None:
        return Path(which_result)

    for candidate in (Path("/usr/bin/blender"), Path("/usr/local/bin/blender")):
        if candidate.exists():
            return candidate

    return None


def _script_path_for_blender(blender: Path, code_path: Path) -> str:
    """Return the path string that blender can open.

    On WSL2, a Windows Blender binary (path starts with /mnt/) cannot access
    Linux /tmp paths directly. Use wslpath -w to produce a UNC path that the
    Windows process can open via the WSL virtual filesystem.
    """
    if not str(blender).startswith("/mnt/"):
        return str(code_path)
    try:
        result = subprocess.run(
            ["wslpath", "-w", str(code_path)],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout.strip()
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass
    return str(code_path)


def classify_result(
    exit_code: int | None,
    stdout: str,
    stderr: str,
) -> Literal["pass", "fail", "error"]:
    combined = stdout + stderr
    if exit_code == 0 and "GOLDEN_OK" in combined:
        return "pass"
    # Blender background mode exits 0 even when a Python script raises an exception.
    # AssertionError anywhere in combined output means the assertion ran but failed.
    if "AssertionError" in combined:
        return "fail"
    return "error"


def exception_message_from(
    exit_code: int | None,
    stdout: str,
    stderr: str,
    timed_out: bool,
    timeout: int,
) -> str | None:
    if timed_out:
        return f"Script execution timed out after {timeout} seconds"
    combined = stdout + stderr
    # Blender background mode exits 0 even on Python exceptions, so we cannot
    # rely on exit_code alone. Extract a message whenever GOLDEN_OK is absent.
    if "GOLDEN_OK" in combined:
        return None
    for line in stderr.splitlines():
        stripped = line.strip()
        if (
            stripped
            and not stripped.startswith("Blender ")
            and not stripped.startswith("AL lib:")
        ):
            return stripped[:500]
    return None


def run_task(
    task_data: dict[str, Any],
    blender: Path,
    timeout: int,
) -> TaskResult:
    task_id: str = task_data.get("id", "unknown")
    title: str = task_data.get("title", "")
    difficulty: str = task_data.get("difficulty", "")
    assertions: list[dict[str, Any]] = task_data.get("assertions", [])
    reference_script: str = task_data["reference_script"]

    with tempfile.NamedTemporaryFile(
        mode="w", suffix=".py", delete=False, encoding="utf-8"
    ) as tmp:
        tmp.write(reference_script)
        code_path = Path(tmp.name)

    t0 = time.monotonic()
    timed_out = False
    exit_code: int | None = None
    stdout = ""
    stderr = ""

    try:
        script_arg = _script_path_for_blender(blender, code_path)
        proc = subprocess.run(
            [str(blender), "--background", "--python", script_arg],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        exit_code = proc.returncode
        stdout = proc.stdout
        stderr = proc.stderr
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        exit_code = None
        raw_out = exc.stdout
        raw_err = exc.stderr
        stdout = (
            raw_out.decode(errors="replace")
            if isinstance(raw_out, bytes)
            else (raw_out or "")
        )
        stderr = (
            raw_err.decode(errors="replace")
            if isinstance(raw_err, bytes)
            else (raw_err or "")
        )
    finally:
        code_path.unlink(missing_ok=True)

    duration_ms = (time.monotonic() - t0) * 1000
    status = classify_result(exit_code, stdout, stderr) if not timed_out else "error"
    exc_msg = exception_message_from(exit_code, stdout, stderr, timed_out, timeout)

    return TaskResult(
        task_id=task_id,
        title=title,
        difficulty=difficulty,
        status=status,
        duration_ms=round(duration_ms, 1),
        exit_code=exit_code,
        stdout=stdout[:4000],
        stderr=stderr[:4000],
        exception_message=exc_msg,
        assertions=assertions,
    )


def task_result_to_dict(result: TaskResult) -> dict[str, Any]:
    return dataclasses.asdict(result)


def write_task_result(result: TaskResult, run_dir: Path) -> None:
    path = run_dir / f"{result.task_id}.json"
    path.write_text(json.dumps(task_result_to_dict(result), indent=2), encoding="utf-8")


def build_summary(
    results: list[TaskResult],
    run_timestamp: str,
) -> dict[str, Any]:
    total = len(results)
    passed = sum(1 for r in results if r.status == "pass")
    failed = sum(1 for r in results if r.status == "fail")
    errors = sum(1 for r in results if r.status == "error")
    pass_rate = passed / total if total else 0.0

    by_difficulty: dict[str, dict[str, int]] = {}
    status_key = {"pass": "passed", "fail": "failed", "error": "errors"}
    for r in results:
        d = r.difficulty
        if d not in by_difficulty:
            by_difficulty[d] = {"total": 0, "passed": 0, "failed": 0, "errors": 0}
        by_difficulty[d]["total"] += 1
        by_difficulty[d][status_key[r.status]] += 1

    task_summaries = [
        {
            "task_id": r.task_id,
            "title": r.title,
            "difficulty": r.difficulty,
            "status": r.status,
            "duration_ms": r.duration_ms,
        }
        for r in results
    ]

    return {
        "run_timestamp": run_timestamp,
        "total": total,
        "passed": passed,
        "failed": failed,
        "errors": errors,
        "pass_rate": round(pass_rate, 4),
        "by_difficulty": by_difficulty,
        "tasks": task_summaries,
    }


def write_summary(
    results: list[TaskResult],
    run_dir: Path,
    run_timestamp: str,
) -> None:
    summary = build_summary(results, run_timestamp)
    (run_dir / "summary.json").write_text(
        json.dumps(summary, indent=2), encoding="utf-8"
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run golden task reference scripts in headless Blender.",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=DEFAULT_TIMEOUT,
        help="Per-task timeout in seconds",
    )
    parser.add_argument(
        "--golden-dir",
        type=str,
        default="eval/golden",
        help="Path to golden task directory",
    )
    parser.add_argument(
        "--results-dir",
        type=str,
        default="eval/results",
        help="Path to results output directory",
    )
    args = parser.parse_args()

    golden_dir = Path(args.golden_dir)
    results_base = Path(args.results_dir)

    if not golden_dir.exists():
        print(f"ERROR: {golden_dir} does not exist")
        sys.exit(1)

    task_files = collect_task_files(golden_dir)
    if not task_files:
        print(f"ERROR: no .yaml files found in {golden_dir}")
        sys.exit(1)

    blender = resolve_blender()
    if blender is None:
        print(
            "ERROR: Blender binary not found. "
            "Set BLENDER_BIN=/path/to/blender in .env or ensure blender is in PATH."
        )
        sys.exit(1)

    run_timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    run_dir = results_base / f"run_{run_timestamp}"
    run_dir.mkdir(parents=True, exist_ok=True)

    gitignore = results_base / ".gitignore"
    if not gitignore.exists():
        gitignore.write_text("*\n!.gitignore\n", encoding="utf-8")

    results: list[TaskResult] = []
    n = len(task_files)
    print(f"Running eval-run: {n} golden tasks (timeout {args.timeout}s each)")

    for i, path in enumerate(task_files, 1):
        task_data: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8"))
        tid = task_data.get("id", path.stem)
        ttitle = task_data.get("title", "")
        print(f"  [{i}/{n}] {tid} {ttitle} ...")
        result = run_task(task_data, blender, args.timeout)
        results.append(result)
        write_task_result(result, run_dir)
        status_label = {"pass": "PASS", "fail": "FAIL", "error": "ERROR"}[result.status]
        print(f"      {status_label} ({result.duration_ms:.0f}ms)")

    write_summary(results, run_dir, run_timestamp)
    summary = build_summary(results, run_timestamp)

    print()
    pct = summary["pass_rate"] * 100
    print(f"Summary: {summary['passed']}/{summary['total']} passed ({pct:.1f}%)")
    print(f"Results written to {run_dir}")

    if summary["passed"] < summary["total"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
