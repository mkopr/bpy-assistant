from starlette.testclient import TestClient

from app.main import app


def test_clients_present_after_startup() -> None:
    with TestClient(app) as client:
        assert hasattr(app.state, "qdrant")
        assert hasattr(app.state, "ollama")
        assert app.state.qdrant is not None
        assert app.state.ollama is not None
