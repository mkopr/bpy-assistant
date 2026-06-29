"""Full-stack end-to-end smoke test runner.

Starts all Docker services, waits for health checks, builds the index,
submits smoke queries derived from the golden task set to POST
/api/v1/agent/generate, checks each generated script for hallucinations
and executes it in headless Blender, writes eval/results/e2e_<ts>.json,
tears down, exits non-zero on any failure.

Run via: uv run python scripts/e2e.py
Make target: make e2e
"""

from __future__ import annotations

import argparse
import dataclasses
import datetime
import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import httpx
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scripts.eval_hallucination import (  # noqa: E402
    IndexNotBuiltError,
    check_script,
    load_symbol_index,
)
from scripts.eval_run import TaskResult, resolve_blender, run_task  # noqa: E402
from scripts.validate_golden import collect_task_files  # noqa: E402

API_BASE_URL = "http://localhost:8000"
RESULTS_DIR = Path("eval/results")
GOLDEN_DIR = Path("eval/golden")
INDEX_FILE = Path("introspected_chunks.json")
DEFAULT_TIMEOUT_S = 300
DEFAULT_PER_QUERY_TIMEOUT_S = 120
DEFAULT_BLENDER_TIMEOUT_S = 60


@dataclass
class SmokeQueryResult:
    task_id: str
    title: str
    query: str
    status: Literal["pass", "fail", "error"]
    failure_stage: str | None
    failure_detail: str | None
    blender_status: Literal["pass", "fail", "error"] | None
    hallucination_count: int
    generated_script_len: int
    blender_output_len: int


def _docker_compose_up(timeout_s: int = DEFAULT_TIMEOUT_S) -> None:
    print("--- starting containers ---")
    result = subprocess.run(
        ["docker", "compose", "up", "-d"],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError("docker compose up failed:\n" + result.stderr)
    print(f"--- polling health checks (every 5 s, timeout {timeout_s} s) ---")
    elapsed = 0
    while elapsed < timeout_s:
        try:
            with httpx.Client(timeout=httpx.Timeout(5.0)) as poll_client:
                resp = poll_client.get(f"{API_BASE_URL}/health")
                if resp.status_code == 200:
                    print("--- all services healthy ---")
                    return
        except httpx.TransportError:
            pass
        print(f"  [{elapsed}s] waiting...")
        time.sleep(5)
        elapsed += 5
    raise RuntimeError(
        f"Services did not become healthy within {timeout_s} seconds. "
        "Check logs with: docker compose logs"
    )


def _docker_compose_down() -> None:
    print("--- tearing down containers ---")
    result = subprocess.run(
        ["docker", "compose", "down", "--remove-orphans"],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        print(result.stderr)
    print("--- done ---")


def _build_index() -> None:
    print("Building index...")
    env = {
        **os.environ,
        "OLLAMA_BASE_URL": "http://localhost:11434",
        "QDRANT_URL": "http://localhost:6333",
    }
    result = subprocess.run(
        ["uv", "run", "python", "scripts/index.py"],
        capture_output=True,
        text=True,
        env=env,
    )
    if result.returncode != 0:
        raise RuntimeError("Index build failed: " + result.stderr)
    print("Index built.")


def _load_smoke_queries(golden_dir: Path) -> list[dict[str, Any]]:
    if not golden_dir.exists():
        raise RuntimeError(f"Golden task directory not found: {golden_dir}")
    task_files = collect_task_files(golden_dir)
    if not task_files:
        raise RuntimeError(f"No .yaml files found in {golden_dir}")
    tasks: list[dict[str, Any]] = []
    for path in task_files:
        data: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8"))
        tasks.append(data)
    return tasks


def _call_generate(
    task: str,
    version: str,
    client: httpx.Client,
    timeout_s: int = DEFAULT_PER_QUERY_TIMEOUT_S,
) -> dict[str, Any]:
    try:
        resp = client.post(
            API_BASE_URL + "/api/v1/agent/generate",
            json={"task": task, "version": version, "limit": 5, "rerank": True},
            timeout=httpx.Timeout(timeout_s),
        )
    except httpx.TimeoutException:
        raise RuntimeError(f"generate timed out after {timeout_s} seconds")
    if resp.status_code != 200:
        raise RuntimeError(
            f"generate returned HTTP {resp.status_code}: {resp.text[:500]}"
        )
    result: dict[str, Any] = resp.json()
    return result


def _run_smoke_query(
    task_data: dict[str, Any],
    client: httpx.Client,
    symbol_index: frozenset[str],
    blender: Path,
    blender_timeout_s: int = DEFAULT_BLENDER_TIMEOUT_S,
    generate_timeout_s: int = DEFAULT_PER_QUERY_TIMEOUT_S,
) -> SmokeQueryResult:
    task_id: str = task_data.get("id", "unknown")
    title: str = task_data.get("title", "")
    version: str = str(task_data.get("blender_version", "4.2"))
    query = " ".join(str(s) for s in task_data.get("steps", []))

    status: Literal["pass", "fail", "error"] = "pass"
    failure_stage: str | None = None
    failure_detail: str | None = None
    blender_status: Literal["pass", "fail", "error"] | None = None
    hallucination_count = 0
    generated_script_len = 0
    blender_output_len = 0

    try:
        response = _call_generate(query, version, client, generate_timeout_s)
    except RuntimeError as exc:
        return SmokeQueryResult(
            task_id=task_id,
            title=title,
            query=query,
            status="error",
            failure_stage="generate",
            failure_detail=str(exc),
            blender_status=None,
            hallucination_count=0,
            generated_script_len=0,
            blender_output_len=0,
        )

    script: str | None = response.get("script")
    if not script:
        return SmokeQueryResult(
            task_id=task_id,
            title=title,
            query=query,
            status="error",
            failure_stage="generate",
            failure_detail="empty script",
            blender_status=None,
            hallucination_count=0,
            generated_script_len=0,
            blender_output_len=0,
        )

    generated_script_len = len(script)
    blender_output = response.get("blender_output") or ""
    blender_output_len = len(blender_output)

    verdict = check_script(task_id, script, symbol_index)
    hallucination_count = len(verdict.hallucinations)
    if hallucination_count > 0:
        status = "fail"
        failure_stage = "hallucination"
        failure_detail = ", ".join(
            f"{h.symbol} (line {h.line})" for h in verdict.hallucinations
        )

    task_data_for_blender: dict[str, Any] = {**task_data, "reference_script": script}
    blender_result: TaskResult = run_task(
        task_data_for_blender, blender, blender_timeout_s
    )
    blender_status = blender_result.status

    if blender_result.status != "pass" and status == "pass":
        status = "fail"
        failure_stage = "blender"
        failure_detail = blender_result.exception_message or (
            blender_result.stderr[:200]
            if blender_result.stderr
            else "blender execution failed"
        )

    return SmokeQueryResult(
        task_id=task_id,
        title=title,
        query=query,
        status=status,
        failure_stage=failure_stage,
        failure_detail=failure_detail,
        blender_status=blender_status,
        hallucination_count=hallucination_count,
        generated_script_len=generated_script_len,
        blender_output_len=blender_output_len,
    )


def _build_e2e_summary(
    results: list[SmokeQueryResult],
    run_timestamp: str,
) -> dict[str, Any]:
    total = len(results)
    passed = sum(1 for r in results if r.status == "pass")
    failed = sum(1 for r in results if r.status == "fail")
    errors = sum(1 for r in results if r.status == "error")
    pass_rate = passed / total if total else 0.0

    failure_stages: dict[str, int] = {}
    for r in results:
        if r.failure_stage is not None:
            failure_stages[r.failure_stage] = failure_stages.get(r.failure_stage, 0) + 1

    return {
        "run_timestamp": run_timestamp,
        "total": total,
        "passed": passed,
        "failed": failed,
        "errors": errors,
        "pass_rate": round(pass_rate, 4),
        "failure_stages": failure_stages,
        "tasks": [dataclasses.asdict(r) for r in results],
    }


def write_results(results: list[SmokeQueryResult], run_timestamp: str) -> Path:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    gitignore = RESULTS_DIR / ".gitignore"
    if not gitignore.exists():
        gitignore.write_text("*\n!.gitignore\n", encoding="utf-8")
    out_path = RESULTS_DIR / f"e2e_{run_timestamp}.json"
    summary = _build_e2e_summary(results, run_timestamp)
    out_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return out_path


def _print_failure_summary(results: list[SmokeQueryResult]) -> None:
    failures = [r for r in results if r.status != "pass"]
    if not failures:
        return
    print("\nFAILED QUERIES:")
    for r in failures:
        print(
            f"  [{r.task_id}] {r.title}"
            f" — stage: {r.failure_stage}"
            f" — detail: {r.failure_detail}"
        )


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Full-stack end-to-end smoke test: starts services, builds index, "
            "runs smoke queries, tears down."
        )
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=DEFAULT_TIMEOUT_S,
        help="Health check timeout in seconds",
    )
    parser.add_argument(
        "--per-query-timeout",
        type=int,
        default=DEFAULT_PER_QUERY_TIMEOUT_S,
        help="Per-query generate timeout in seconds",
    )
    parser.add_argument(
        "--blender-timeout",
        type=int,
        default=DEFAULT_BLENDER_TIMEOUT_S,
        help="Per-task Blender timeout in seconds",
    )
    parser.add_argument(
        "--golden-dir",
        type=str,
        default="eval/golden",
        help="Path to golden task directory",
    )
    parser.add_argument(
        "--skip-teardown",
        action="store_true",
        help="Skip container teardown (for debugging)",
    )
    args = parser.parse_args()

    golden_dir = Path(args.golden_dir)

    try:
        task_list = _load_smoke_queries(golden_dir)
    except RuntimeError as exc:
        print(f"ERROR: {exc}")
        sys.exit(1)

    blender = resolve_blender()
    if blender is None:
        print(
            "ERROR: Blender binary not found. "
            "Set BLENDER_BIN=/path/to/blender in .env or ensure blender is in PATH."
        )
        sys.exit(1)

    try:
        symbol_index = load_symbol_index(INDEX_FILE)
    except IndexNotBuiltError:
        print("WARNING: Symbol index not found. Hallucination checks will be skipped.")
        symbol_index = frozenset()

    try:
        _docker_compose_up(timeout_s=args.timeout)
        _build_index()
    except RuntimeError as exc:
        print(f"ERROR: {exc}")
        if not args.skip_teardown:
            _docker_compose_down()
        sys.exit(1)

    results: list[SmokeQueryResult] = []
    try:
        with httpx.Client(
            base_url=API_BASE_URL,
            timeout=httpx.Timeout(args.per_query_timeout),
        ) as client:
            n = len(task_list)
            print(f"\nRunning {n} smoke queries...")
            for i, td in enumerate(task_list, 1):
                tid = td.get("id", f"query_{i}")
                ttitle = td.get("title", "")
                print(f"  [{i}/{n}] {tid} — {ttitle}")
                result = _run_smoke_query(
                    td,
                    client,
                    symbol_index,
                    blender,
                    args.blender_timeout,
                    args.per_query_timeout,
                )
                results.append(result)
                label = {"pass": "PASS", "fail": "FAIL", "error": "ERROR"}[
                    result.status
                ]
                print(f"      {label}")
    finally:
        if not args.skip_teardown:
            _docker_compose_down()

    run_timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = write_results(results, run_timestamp)
    summary = _build_e2e_summary(results, run_timestamp)

    pct = summary["pass_rate"] * 100
    print(f"\nResults written to {out_path}")
    print(f"Summary: {summary['passed']}/{summary['total']} passed ({pct:.1f}%)")

    if any(r.status != "pass" for r in results):
        _print_failure_summary(results)
        sys.exit(1)

    sys.exit(0)


if __name__ == "__main__":
    main()
