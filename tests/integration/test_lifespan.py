from starlette.testclient import TestClient

from app.main import app


def test_clients_present_after_startup(client: TestClient) -> None:
    assert hasattr(app.state, "qdrant")
    assert hasattr(app.state, "ollama")
    assert app.state.qdrant is not None
    assert app.state.ollama is not None


def test_arq_pool_present_after_startup(client: TestClient) -> None:
    assert hasattr(app.state, "arq")
    assert app.state.arq is not None
