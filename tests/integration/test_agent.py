"""Integration tests for POST /api/v1/ask and POST /api/v1/agent/run."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import HTTPException
from starlette.testclient import TestClient

from app.agent.schemas import AgentGenerateResponse, AgentRunResponse, IterationLog
from app.retrieval.schemas import SearchResponse
from scripts.inventory import BLENDER_VERSION


def test_ask_missing_collection_returns_404(client: TestClient) -> None:
    response = client.post(
        "/api/v1/ask",
        json={"query": "bpy.types.Object", "version": "0.0.0", "limit": 5},
    )
    assert response.status_code == 404


def test_ask_request_schema_rejects_missing_version(client: TestClient) -> None:
    response = client.post("/api/v1/ask", json={"query": "test"})
    assert response.status_code == 422


def test_ask_streams_correct_content_type_header(client: TestClient) -> None:
    with patch(
        "app.agent.router.prepare_generation",
        new_callable=AsyncMock,
        return_value=(False, "", []),
    ):
        response = client.post(
            "/api/v1/ask",
            json={"query": "test", "version": BLENDER_VERSION, "limit": 5},
        )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")


def test_ask_not_found_path_emits_not_found_event(client: TestClient) -> None:
    with patch(
        "app.agent.router.prepare_generation",
        new_callable=AsyncMock,
        return_value=(False, "", []),
    ):
        response = client.post(
            "/api/v1/ask",
            json={"query": "test", "version": BLENDER_VERSION, "limit": 5},
        )
    assert "not_found" in response.text
    assert "event: not_found" in response.text


def test_ask_streams_no_cache_control_header(client: TestClient) -> None:
    with patch(
        "app.agent.router.prepare_generation",
        new_callable=AsyncMock,
        return_value=(False, "", []),
    ):
        response = client.post(
            "/api/v1/ask",
            json={"query": "test", "version": BLENDER_VERSION, "limit": 5},
        )
    assert "cache-control" in response.headers
    assert response.headers["cache-control"] == "no-cache"


# ── POST /api/v1/agent/run ───────────────────────────────────────────────────


def test_agent_run_request_schema_rejects_empty_steps(client: TestClient) -> None:
    response = client.post("/api/v1/agent/run", json={"steps": []})
    assert response.status_code == 422


def test_agent_run_request_schema_rejects_missing_steps(client: TestClient) -> None:
    response = client.post("/api/v1/agent/run", json={})
    assert response.status_code == 422


def test_agent_run_mcp_unavailable_returns_503(client: TestClient) -> None:
    mock_sse_cm = MagicMock()
    mock_sse_cm.__aenter__ = AsyncMock(side_effect=ConnectionRefusedError("refused"))
    mock_sse_cm.__aexit__ = AsyncMock(return_value=False)
    mock_sse = MagicMock(return_value=mock_sse_cm)

    with patch("app.agent.loop.sse_client", mock_sse):
        response = client.post(
            "/api/v1/agent/run",
            json={"steps": ["1. add a cube"]},
        )

    assert response.status_code == 503
    assert "MCP" in response.json()["detail"]


def test_agent_run_returns_200_with_correct_response_shape(client: TestClient) -> None:
    fake_response = AgentRunResponse(
        answer="done",
        iterations=[],
        iteration_limit_reached=False,
        total_iterations=1,
    )
    with patch(
        "app.agent.router.run_agent_loop",
        new_callable=AsyncMock,
        return_value=fake_response,
    ):
        response = client.post(
            "/api/v1/agent/run",
            json={"steps": ["1. add a cube"]},
        )

    assert response.status_code == 200
    body = response.json()
    assert body["answer"] == "done"
    assert "iteration_limit_reached" in body
    assert body["total_iterations"] == 1


def test_agent_run_limit_hit_returns_200_not_error(client: TestClient) -> None:
    fake_response = AgentRunResponse(
        answer=None,
        iterations=[
            IterationLog(
                iteration=1,
                tool="execute_bpy",
                arguments={"code": "pass"},
                status="error",
            )
        ],
        iteration_limit_reached=True,
        total_iterations=1,
    )
    with patch(
        "app.agent.router.run_agent_loop",
        new_callable=AsyncMock,
        return_value=fake_response,
    ):
        response = client.post(
            "/api/v1/agent/run",
            json={"steps": ["1. do something"]},
        )

    assert response.status_code == 200
    body = response.json()
    assert body["iteration_limit_reached"] is True
    assert body["answer"] is None


# ── POST /api/v1/agent/generate ──────────────────────────────────────────────


def test_agent_generate_schema_rejects_missing_task(client: TestClient) -> None:
    response = client.post(
        "/api/v1/agent/generate",
        json={"version": BLENDER_VERSION},
    )
    assert response.status_code == 422


def test_agent_generate_schema_rejects_missing_version(client: TestClient) -> None:
    response = client.post(
        "/api/v1/agent/generate",
        json={"task": "add a cube"},
    )
    assert response.status_code == 422


def test_agent_generate_mcp_unavailable_returns_503(client: TestClient) -> None:
    mock_sse_cm = MagicMock()
    mock_sse_cm.__aenter__ = AsyncMock(side_effect=ConnectionRefusedError("refused"))
    mock_sse_cm.__aexit__ = AsyncMock(return_value=False)
    mock_sse = MagicMock(return_value=mock_sse_cm)
    with (
        patch("app.agent.loop.sse_client", mock_sse),
        patch(
            "app.agent.loop.hybrid_search",
            new_callable=AsyncMock,
            return_value=SearchResponse(query="q", results=[]),
        ),
    ):
        response = client.post(
            "/api/v1/agent/generate",
            json={"task": "add a cube", "version": BLENDER_VERSION},
        )
    assert response.status_code == 503
    assert "MCP" in response.json()["detail"]


def test_agent_generate_rag_collection_missing_returns_404(client: TestClient) -> None:
    with patch(
        "app.agent.loop.hybrid_search",
        new_callable=AsyncMock,
        side_effect=HTTPException(
            status_code=404, detail="Collection not found. Run make index first."
        ),
    ):
        response = client.post(
            "/api/v1/agent/generate",
            json={"task": "add a cube", "version": "0.0.0"},
        )
    assert response.status_code == 404


def test_agent_generate_returns_200_with_correct_response_shape(
    client: TestClient,
) -> None:
    fake_response = AgentGenerateResponse(
        script="import bpy",
        blender_output="",
        winning_iteration=1,
        last_error=None,
        iterations=[],
        iteration_limit_reached=False,
        total_iterations=1,
    )
    with patch(
        "app.agent.router.run_generate_loop",
        new_callable=AsyncMock,
        return_value=fake_response,
    ):
        response = client.post(
            "/api/v1/agent/generate",
            json={"task": "add a cube", "version": BLENDER_VERSION},
        )
    assert response.status_code == 200
    body = response.json()
    assert body["script"] == "import bpy"
    assert body["winning_iteration"] == 1
    assert body["iteration_limit_reached"] is False
    assert "blender_output" in body
    assert "last_error" in body
    assert "iterations" in body
    assert "total_iterations" in body


def test_agent_generate_limit_hit_returns_200_not_error(client: TestClient) -> None:
    fake_response = AgentGenerateResponse(
        script=None,
        blender_output=None,
        winning_iteration=None,
        last_error="SyntaxError: invalid syntax",
        iterations=[
            IterationLog(
                iteration=1,
                tool="execute_bpy",
                arguments={"code": "bad code"},
                status="error",
            )
        ],
        iteration_limit_reached=True,
        total_iterations=1,
    )
    with patch(
        "app.agent.router.run_generate_loop",
        new_callable=AsyncMock,
        return_value=fake_response,
    ):
        response = client.post(
            "/api/v1/agent/generate",
            json={
                "task": "broken task",
                "version": BLENDER_VERSION,
                "max_iterations": 1,
            },
        )
    assert response.status_code == 200
    body = response.json()
    assert body["iteration_limit_reached"] is True
    assert body["script"] is None
    assert body["last_error"] == "SyntaxError: invalid syntax"


# ── POST /api/v1/agent/graph-run ─────────────────────────────────────────────


def test_graph_run_request_schema_rejects_empty_steps(client: TestClient) -> None:
    response = client.post("/api/v1/agent/graph-run", json={"steps": []})
    assert response.status_code == 422


def test_graph_run_request_schema_rejects_missing_steps(client: TestClient) -> None:
    response = client.post("/api/v1/agent/graph-run", json={})
    assert response.status_code == 422


def test_graph_run_mcp_unavailable_returns_503(client: TestClient) -> None:
    mock_cm = MagicMock()
    mock_cm.__aenter__ = AsyncMock(side_effect=ConnectionRefusedError("refused"))
    mock_cm.__aexit__ = AsyncMock(return_value=False)
    with patch("app.agent.graph.mcp_tools_session", return_value=mock_cm):
        response = client.post(
            "/api/v1/agent/graph-run",
            json={"steps": ["1. add a cube"]},
        )
    assert response.status_code == 503
    assert "MCP" in response.json()["detail"]


def test_graph_run_returns_200_with_correct_response_shape(client: TestClient) -> None:
    fake = AgentRunResponse(
        answer="done",
        iterations=[],
        iteration_limit_reached=False,
        total_iterations=1,
    )
    with patch(
        "app.agent.router.run_graph_loop",
        new_callable=AsyncMock,
        return_value=fake,
    ):
        response = client.post(
            "/api/v1/agent/graph-run",
            json={"steps": ["1. add a cube"]},
        )
    assert response.status_code == 200
    body = response.json()
    assert body["answer"] == "done"
    assert "iteration_limit_reached" in body
    assert body["total_iterations"] == 1


def test_graph_run_limit_hit_returns_200_not_error(client: TestClient) -> None:
    fake = AgentRunResponse(
        answer=None,
        iterations=[
            IterationLog(
                iteration=1,
                tool="execute_bpy",
                arguments={"code": "pass"},
                status="error",
            )
        ],
        iteration_limit_reached=True,
        total_iterations=1,
    )
    with patch(
        "app.agent.router.run_graph_loop",
        new_callable=AsyncMock,
        return_value=fake,
    ):
        response = client.post(
            "/api/v1/agent/graph-run",
            json={"steps": ["1. do something"]},
        )
    assert response.status_code == 200
    body = response.json()
    assert body["iteration_limit_reached"] is True
    assert body["answer"] is None


def test_graph_run_and_agent_run_share_response_schema(client: TestClient) -> None:
    same_response = AgentRunResponse(
        answer="x",
        iterations=[],
        iteration_limit_reached=False,
        total_iterations=1,
    )
    with (
        patch(
            "app.agent.router.run_agent_loop",
            new_callable=AsyncMock,
            return_value=same_response,
        ),
        patch(
            "app.agent.router.run_graph_loop",
            new_callable=AsyncMock,
            return_value=same_response,
        ),
    ):
        r_run = client.post("/api/v1/agent/run", json={"steps": ["1. add a cube"]})
        r_graph = client.post(
            "/api/v1/agent/graph-run", json={"steps": ["1. add a cube"]}
        )
    assert r_run.status_code == 200
    assert r_graph.status_code == 200
    assert set(r_run.json().keys()) == set(r_graph.json().keys())
