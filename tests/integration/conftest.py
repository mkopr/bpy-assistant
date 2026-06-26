from collections.abc import Generator
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from starlette.testclient import TestClient

from app.main import app


@pytest.fixture(autouse=True, scope="module")
def _env() -> Generator[None]:
    mp = pytest.MonkeyPatch()
    mp.setenv("QDRANT_URL", "http://localhost:6333")
    mp.setenv("OLLAMA_BASE_URL", "http://localhost:11434")
    mp.setenv("REDIS_URL", "redis://localhost:6379")
    yield
    mp.undo()


def _arq_pool_mock() -> MagicMock:
    pool = MagicMock()
    pool.close = AsyncMock()
    return pool


@pytest.fixture
def client() -> Generator[TestClient]:
    mock_pool = _arq_pool_mock()
    with patch("app.main.create_pool", new_callable=AsyncMock, return_value=mock_pool):
        with TestClient(app) as c:
            yield c
