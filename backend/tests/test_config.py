from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.core.config import Settings, load_settings, save_settings
from app.utils.errors import ConfigError


def test_explicit_missing_file_raises(tmp_path: Path) -> None:
    # 显式路径不存在必须报错，不允许静默使用默认值
    with pytest.raises(ConfigError):
        load_settings(tmp_path / "absent.json")


def test_load_json_and_merge(tmp_path: Path) -> None:
    cfg = tmp_path / "settings.json"
    db_path = tmp_path / "custom" / "db.sqlite"
    cfg.write_text(
        json.dumps(
            {
                "server": {"port": 8100},
                "scheduler": {"max_concurrent_profiles": 2},
                "storage": {"database": str(db_path)},
            }
        ),
        encoding="utf-8",
    )
    settings = load_settings(cfg)
    assert settings.server.port == 8100
    assert settings.server.host == "127.0.0.1"  # 未覆盖字段保留默认值
    assert settings.scheduler.max_concurrent_profiles == 2
    assert settings.scheduler.default_timeout == 300
    assert settings.database_path == db_path
    assert settings.database_path.is_absolute()


def test_relative_paths_resolve_under_project_root(tmp_path: Path) -> None:
    settings = Settings()
    settings.storage.downloads = "./downloads"
    assert settings.downloads_dir.is_absolute()
    assert settings.downloads_dir.name == "downloads"


def test_invalid_json_raises(tmp_path: Path) -> None:
    cfg = tmp_path / "settings.json"
    cfg.write_text("{ not json", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_settings(cfg)


def test_invalid_value_raises(tmp_path: Path) -> None:
    cfg = tmp_path / "settings.json"
    cfg.write_text(json.dumps({"scheduler": {"max_concurrent_profiles": 0}}), encoding="utf-8")
    with pytest.raises(ConfigError):
        load_settings(cfg)


def test_save_roundtrip(tmp_path: Path) -> None:
    cfg = tmp_path / "settings.json"
    settings = Settings()
    settings.server.port = 8200
    saved = save_settings(settings, cfg)
    assert saved == cfg
    reloaded = load_settings(cfg)
    assert reloaded.server.port == 8200
    assert "config_path" not in json.loads(cfg.read_text(encoding="utf-8"))


def test_services_config_roundtrip(tmp_path: Path) -> None:
    cfg = tmp_path / "settings.json"
    settings = Settings()
    settings.services = {"captcha": "http://127.0.0.1:9900"}
    save_settings(settings, cfg)
    reloaded = load_settings(cfg)
    assert reloaded.services == {"captcha": "http://127.0.0.1:9900"}
