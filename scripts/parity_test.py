from __future__ import annotations

import argparse
import logging
import os
import sys
from dataclasses import dataclass

import httpx

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
logger = logging.getLogger(__name__)


@dataclass
class EndpointResult:
    endpoint: str
    status_code: int
    answer: str | None
    iteration_limit_reached: bool
    total_iterations: int
    tool_sequence: list[str]
    error_detail: str | None


@dataclass
class ParityDiff:
    field: str
    p3_value: object
    p4_value: object


def call_endpoint(
    client: httpx.Client,
    base_url: str,
    path: str,
    payload: dict[str, object],
) -> EndpointResult:
    try:
        response = client.post(base_url + path, json=payload, timeout=120.0)
    except Exception as exc:
        return EndpointResult(
            endpoint=path,
            status_code=0,
            answer=None,
            iteration_limit_reached=False,
            total_iterations=0,
            tool_sequence=[],
            error_detail=str(exc),
        )
    if response.status_code == 200:
        body = response.json()
        return EndpointResult(
            endpoint=path,
            status_code=200,
            answer=body.get("answer"),
            iteration_limit_reached=bool(body.get("iteration_limit_reached", False)),
            total_iterations=int(body.get("total_iterations", 0)),
            tool_sequence=[it["tool"] for it in body.get("iterations", [])],
            error_detail=None,
        )
    try:
        body = response.json()
        error_detail = str(body.get("detail", response.text))
    except Exception:
        error_detail = response.text
    return EndpointResult(
        endpoint=path,
        status_code=response.status_code,
        answer=None,
        iteration_limit_reached=False,
        total_iterations=0,
        tool_sequence=[],
        error_detail=error_detail,
    )


def compare_results(p3: EndpointResult, p4: EndpointResult) -> list[ParityDiff]:
    diffs: list[ParityDiff] = []
    for field in (
        "status_code",
        "iteration_limit_reached",
        "total_iterations",
        "tool_sequence",
    ):
        v3 = getattr(p3, field)
        v4 = getattr(p4, field)
        if v3 != v4:
            diffs.append(ParityDiff(field=field, p3_value=v3, p4_value=v4))
    return diffs


def log_result(result: EndpointResult) -> None:
    print(f"  endpoint:                {result.endpoint}")
    print(f"  status_code:             {result.status_code}")
    print(f"  iteration_limit_reached: {result.iteration_limit_reached}")
    print(f"  total_iterations:        {result.total_iterations}")
    print(f"  tool_sequence:           {result.tool_sequence}")
    if result.error_detail is not None:
        print(f"  error_detail:            {result.error_detail}")
    else:
        print(f"  answer[:200]:            {(result.answer or '')[:200]!r}")


def log_diff(diffs: list[ParityDiff]) -> None:
    if not diffs:
        print("PARITY OK — no behavioral differences")
        return
    print("PARITY DIFF —")
    for d in diffs:
        print(f"  {d.field}: p3={d.p3_value!r}  p4={d.p4_value!r}")


def run_scenario(
    client: httpx.Client,
    base_url: str,
    name: str,
    steps: list[str],
    max_iterations: int | None,
) -> bool:
    print(f"\n{'=' * 60}")
    print(f"Scenario: {name}")
    print(f"Steps: {steps}")
    if max_iterations is not None:
        print(f"max_iterations: {max_iterations}")
    print()

    payload: dict[str, object] = {"steps": steps}
    if max_iterations is not None:
        payload["max_iterations"] = max_iterations

    logger.info("calling /api/v1/agent/run ...")
    p3 = call_endpoint(client, base_url, "/api/v1/agent/run", payload)
    print("Phase 3 (/api/v1/agent/run):")
    log_result(p3)
    print()

    logger.info("calling /api/v1/agent/graph-run ...")
    p4 = call_endpoint(client, base_url, "/api/v1/agent/graph-run", payload)
    print("Phase 4 (/api/v1/agent/graph-run):")
    log_result(p4)
    print()

    diffs = compare_results(p3, p4)
    log_diff(diffs)
    return len(diffs) == 0


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Parity test: compare Phase 3 and Phase 4 agent endpoints."
    )
    parser.add_argument(
        "--base-url",
        default=os.environ.get("BASE_URL", "http://localhost:8000"),
        help="Base URL of the running API (default: http://localhost:8000)",
    )
    parser.add_argument(
        "--scenario",
        choices=["all", "success", "fix", "cap"],
        default="all",
        help="Which scenario(s) to run (default: all)",
    )
    parser.add_argument(
        "--max-iterations",
        type=int,
        default=None,
        help="Override max_iterations for the fix scenario",
    )
    args = parser.parse_args()

    success_steps = ["1. Create a default cube using bpy.ops.mesh.primitive_cube_add()"]
    fix_steps = [
        "1. Create a UV sphere",
        "2. Rename it to MySphere",
        "3. Set its location to (1, 2, 3)",
    ]
    cap_steps = fix_steps

    results: list[bool] = []

    with httpx.Client(timeout=120.0) as client:
        if args.scenario in ("all", "success"):
            ok = run_scenario(client, args.base_url, "success", success_steps, None)
            results.append(ok)

        if args.scenario in ("all", "fix"):
            ok = run_scenario(
                client, args.base_url, "fix", fix_steps, args.max_iterations
            )
            results.append(ok)

        if args.scenario in ("all", "cap"):
            ok = run_scenario(client, args.base_url, "cap", cap_steps, 1)
            results.append(ok)

    sys.exit(0 if all(results) else 1)


if __name__ == "__main__":
    main()
