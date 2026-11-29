from __future__ import annotations

import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
TESTS_DIR = Path(__file__).resolve().parent
for path in (str(BACKEND_DIR), str(TESTS_DIR)):
    if path not in sys.path:
        sys.path.insert(0, path)

from app.core.config import Settings  # noqa: E402
from app.managers.profile_manager import ProfileManager  # noqa: E402
from fakes import FakeBrowser, FakeBrowserFactory  # noqa: E402


@pytest.fixture
def tmp_settings(tmp_path: Path) -> Settings:
    settings = Settings()
    settings.storage.database = str(tmp_path / "data" / "test.db")
    settings.storage.logs = str(tmp_path / "logs")
    settings.storage.downloads = str(tmp_path / "downloads")
    settings.storage.screenshots = str(tmp_path / "screenshots")
    settings.storage.profiles = str(tmp_path / "profiles")
    settings.storage.workflows = str(tmp_path / "workflows")
    settings.storage.knowledge = str(tmp_path / "knowledge")
    settings.config_path = tmp_path / "settings.json"
    settings.ensure_directories()
    return settings


@pytest.fixture
def fake_factory() -> FakeBrowserFactory:
    FakeBrowser.instances.clear()
    return FakeBrowserFactory()


@pytest.fixture
def pm(tmp_settings: Settings, fake_factory: FakeBrowserFactory):
    # seed_path 指向不存在的文件：单元测试不导入真实 config/profiles.json
    manager = ProfileManager(
        tmp_settings,
        browser_factory=fake_factory,
        seed_path=tmp_settings.config_path.parent / "no_seed.json",
    )
    yield manager
    manager.shutdown(close_browsers=True)
