from collections.abc import Generator

import pytest
from starlette.testclient import TestClient

from app.main import app


@pytest.fixture(autouse=True, scope="module")
def _env() -> Generator[None]:
    mp = pytest.MonkeyPatch()
    mp.setenv("QDRANT_URL", "http://localhost:6333")
    mp.setenv("OLLAMA_BASE_URL", "http://localhost:11434")
    yield
    mp.undo()


@pytest.fixture
def client() -> Generator[TestClient]:
    with TestClient(app) as c:
        yield c
