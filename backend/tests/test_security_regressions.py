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
        assert client.get("/files/downloads/private.txt", headers=headers).text == "private"
        assert client.get("/files/screenshots/private.png", headers=headers).content == b"not-a-real-image"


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
