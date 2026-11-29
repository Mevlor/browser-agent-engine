from __future__ import annotations

import io

from fastapi.testclient import TestClient

from app.core.engine import BrowserAgentEngine
from app.main import create_app


def test_token_auth_protects_task_artifacts(tmp_settings, fake_factory) -> None:
    """Downloads and screenshots must share the API authentication boundary."""
    tmp_settings.server.auth_token = "artifact-secret"
    tmp_settings.downloads_dir.mkdir(parents=True, exist_ok=True)
    tmp_settings.screenshots_dir.mkdir(parents=True, exist_ok=True)
    (tmp_settings.downloads_dir / "private.txt").write_text("private", encoding="utf-8")
    (tmp_settings.screenshots_dir / "private.png").write_bytes(b"not-a-real-image")

    engine = BrowserAgentEngine(tmp_settings, browser_factory=fake_factory, auto_retry=False)
    app = create_app(tmp_settings, engine=engine, enable_mcp=False)
    with TestClient(app) as client:
        assert client.get("/files/downloads/private.txt").status_code == 401
        assert client.get("/files/screenshots/private.png").status_code == 401
        headers = {"X-Auth-Token": "artifact-secret"}
        # An authenticated API call establishes a same-origin HttpOnly cookie so
        # browser-native image and download requests can carry the credential.
        assert client.get("/api/system/status", headers=headers).status_code == 200
        assert client.cookies.get("ba_auth_token") == "artifact-secret"
        assert client.get("/files/downloads/private.txt").text == "private"
        assert client.get("/files/screenshots/private.png").content == b"not-a-real-image"


def test_workflow_upload_is_bounded_before_full_read(tmp_settings, fake_factory, monkeypatch) -> None:
    """An oversized multipart upload is rejected by the bounded route read."""
    from app.managers.workflow_package import MAX_ARCHIVE_BYTES

    engine = BrowserAgentEngine(tmp_settings, browser_factory=fake_factory, auto_retry=False)
    app = create_app(tmp_settings, engine=engine, enable_mcp=False)
    payload = b"x" * (MAX_ARCHIVE_BYTES + 1024)
    with TestClient(app) as client:
        response = client.post(
            "/api/workflows/import",
            files={"file": ("oversized.zip", io.BytesIO(payload), "application/zip")},
        )
    assert response.status_code == 400
    assert "超过" in response.json()["error"]["message"]


def test_restart_required_settings_are_persisted(tmp_settings, fake_factory) -> None:
    """Restart-required values must be saved, not merely reported to the UI."""
    import json

    engine = BrowserAgentEngine(tmp_settings, browser_factory=fake_factory, auto_retry=False)
    app = create_app(tmp_settings, engine=engine, enable_mcp=False)
    payload = {
        "server_host": "127.0.0.2",
        "server_port": 8123,
        "log_retention_days": 21,
        "downloads": "./new_downloads",
    }
    with TestClient(app) as client:
        response = client.put("/api/system/settings", json=payload)
        assert response.status_code == 200, response.text
        body = response.json()
        assert "server.host" in body["applied"]
        assert "server.port" in body["applied"]
        assert "storage.log_retention_days" in body["applied"]
        assert any("storage.downloads" in item for item in body["requires_restart"])
        assert "server.host（需重启服务）" in body["requires_restart"]
        assert body["settings"]["server"]["host"] == "127.0.0.2"
        assert body["settings"]["server"]["port"] == 8123

    saved = json.loads(tmp_settings.config_path.read_text(encoding="utf-8"))
    assert saved["server"]["host"] == "127.0.0.2"
    assert saved["server"]["port"] == 8123
    assert saved["storage"]["log_retention_days"] == 21
    assert saved["storage"]["downloads"] == "./new_downloads"
