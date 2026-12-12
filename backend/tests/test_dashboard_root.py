from fastapi.testclient import TestClient

from token_tracker import main


def test_the_dashboard_is_found_when_it_is_built_after_the_server_started(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "STATIC_DIR", tmp_path)
    client = TestClient(main.app)
    assert "not bundled" in client.get("/").text
    (tmp_path / "index.html").write_text("<html>dashboard</html>")
    assert client.get("/").text == "<html>dashboard</html>"
