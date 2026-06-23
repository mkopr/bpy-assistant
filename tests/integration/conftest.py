from collections.abc import Generator

import pytest
from starlette.testclient import TestClient

from app.main import app


@pytest.fixture(autouse=True, scope="module")
def _env() -> Generator[None, None, None]:
    mp = pytest.MonkeyPatch()
    mp.setenv("QDRANT_URL", "http://localhost:6333")
    mp.setenv("OLLAMA_BASE_URL", "http://localhost:11434")
    yield
    mp.undo()


@pytest.fixture
def client() -> Generator[TestClient, None, None]:
    with TestClient(app) as c:
        yield c
