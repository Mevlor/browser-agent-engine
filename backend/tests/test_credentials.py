from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from app.managers.credential_store import CredentialStore
from app.utils.errors import CredentialError


def _xlsx_bytes(rows: list[list]) -> bytes:
    import openpyxl

    workbook = openpyxl.Workbook()
    sheet = workbook.active
    for row in rows:
        sheet.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


# ---------------------------- 存储层 ----------------------------
def test_upsert_list_delete_roundtrip(tmp_path: Path) -> None:
    store = CredentialStore(tmp_path / "credentials.json")
    meta = store.upsert("shop_pdd", {"username": "u", "password": "SECRET_VALUE_XYZ"})
    assert meta["alias"] == "shop_pdd"
    assert meta["fields"] == ["password", "username"]

    listed = store.list_meta()
    assert listed[0]["fields"] == ["password", "username"]
    assert "SECRET_VALUE_XYZ" not in json.dumps(listed, ensure_ascii=False)

    assert store.load("shop_pdd")["password"] == "SECRET_VALUE_XYZ"
    assert store.delete("shop_pdd") is True
    assert store.list_meta() == []
    assert store.delete("shop_pdd") is False


def test_upsert_merges_and_removes_fields(tmp_path: Path) -> None:
    store = CredentialStore(tmp_path / "credentials.json")
    store.upsert("a", {"x": "1", "y": "2"})
    store.upsert("a", {"x": "9"}, remove_fields=["y"])
    assert store.load("a") == {"x": "9"}


def test_bad_alias_rejected(tmp_path: Path) -> None:
    store = CredentialStore(tmp_path / "credentials.json")
    for bad in ("", "../evil", "a b", "x" * 65):
        with pytest.raises(CredentialError):
            store.upsert(bad, {"a": "1"})


# ---------------------------- 导入解析 ----------------------------
def test_parse_xlsx_and_csv(tmp_path: Path) -> None:
    store = CredentialStore(tmp_path / "credentials.json")
    rows = store.parse_rows(
        "creds.xlsx",
        _xlsx_bytes([["代号", "username", "password"], ["s1", "u1", "p1"], ["s2", "u2", None]]),
    )
    assert rows == [
        {"alias": "s1", "fields": {"username": "u1", "password": "p1"}},
        {"alias": "s2", "fields": {"username": "u2"}},
    ]

    rows = store.parse_rows("c.csv", "代号,username\ns3,u3\n".encode("utf-8"))
    assert rows == [{"alias": "s3", "fields": {"username": "u3"}}]

    with pytest.raises(CredentialError):
        store.parse_rows("bad.xlsx", _xlsx_bytes([["username", "password"], ["u", "p"]]))
    with pytest.raises(CredentialError):
        store.parse_rows(
            "dup.xlsx",
            _xlsx_bytes([["代号", "username"], ["s1", "u1"], ["s1", "u2"]]),
        )


def test_stage_preview_masks_values_and_apply_handles_conflicts(tmp_path: Path) -> None:
    store = CredentialStore(tmp_path / "credentials.json")
    store.upsert("s1", {"password": "old"})

    rows = store.parse_rows("x.xlsx", _xlsx_bytes([["代号", "password"], ["s1", "NEW_SECRET"], ["s2", "p2"]]))
    staged = store.stage(rows)
    assert staged["total"] == 2
    assert staged["rows"][0]["will_overwrite"] is True
    assert staged["rows"][0]["masked"]["password"] == "•••"
    assert "NEW_SECRET" not in json.dumps(staged, ensure_ascii=False), "预览不得回显值"

    result = store.apply_staged(staged["import_id"], overwrite=False)
    assert result == {"imported": ["s2"], "skipped": ["s1"]}
    assert store.load("s1")["password"] == "old"

    rows = store.parse_rows("x.xlsx", _xlsx_bytes([["代号", "password"], ["s1", "NEW_SECRET"]]))
    staged = store.stage(rows)
    result = store.apply_staged(staged["import_id"], overwrite=True)
    assert result == {"imported": ["s1"], "skipped": []}
    assert store.load("s1")["password"] == "NEW_SECRET"

    with pytest.raises(CredentialError):
        store.apply_staged("nope", overwrite=True)


# ---------------------------- API ----------------------------
@pytest.fixture
def client(tmp_settings, fake_factory):
    from fastapi.testclient import TestClient

    from app.core.engine import BrowserAgentEngine
    from app.main import create_app

    engine = BrowserAgentEngine(tmp_settings, browser_factory=fake_factory, auto_retry=False)
    application = create_app(tmp_settings, engine=engine, enable_mcp=False)
    with TestClient(application) as test_client:
        yield test_client


def test_api_write_only_contract(client) -> None:
    resp = client.put("/api/credentials", json={"alias": "shop_a", "fields": {"password": "API_SECRET_XYZ"}})
    assert resp.status_code == 200
    assert resp.json()["credential"]["fields"] == ["password"]

    resp = client.get("/api/credentials")
    body = resp.json()
    assert body["items"][0]["alias"] == "shop_a"
    assert "API_SECRET_XYZ" not in json.dumps(body, ensure_ascii=False), "列表接口不得回显值"

    resp = client.delete("/api/credentials/shop_a")
    assert resp.json()["deleted"] is True
    assert client.get("/api/credentials").json()["items"] == []


def test_api_template_and_import_flow(client) -> None:
    resp = client.get("/api/credentials/template")
    assert resp.status_code == 200
    assert resp.content.startswith(b"PK")

    resp = client.post(
        "/api/credentials/import/preview",
        files={"file": ("creds.xlsx", _xlsx_bytes([["代号", "password"], ["s1", "IMPORT_SECRET_Q"]]), "application/octet-stream")},
    )
    assert resp.status_code == 200
    preview = resp.json()
    assert preview["rows"][0]["alias"] == "s1"
    assert preview["rows"][0]["masked"]["password"] == "•••"
    assert "IMPORT_SECRET_Q" not in json.dumps(preview, ensure_ascii=False)

    resp = client.post("/api/credentials/import/confirm", json={"import_id": preview["import_id"], "overwrite": True})
    assert resp.status_code == 200
    assert resp.json()["imported"] == ["s1"]


def test_engine_describe_credentials_exposes_contract_only(tmp_settings, fake_factory) -> None:
    """describe_credentials 只给代号与字段名，值永不出现。"""
    from app.core.engine import BrowserAgentEngine

    engine = BrowserAgentEngine(tmp_settings, browser_factory=fake_factory, auto_retry=False)
    try:
        engine.credential_store.upsert("shop_a", {"password": "DESCRIBE_SECRET_Q"})
        meta = engine.describe_credentials()
        assert meta[0]["alias"] == "shop_a"
        assert meta[0]["fields"] == ["password"]
        assert "DESCRIBE_SECRET_Q" not in json.dumps(meta, ensure_ascii=False)
    finally:
        engine.shutdown()
