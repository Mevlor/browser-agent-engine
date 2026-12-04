from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.managers import profile_manager as pm_module
from app.models.profile import ProfileStatus
from app.utils.errors import (
    BrowserAgentError,
    PortAlreadyInUse,
    ProfileAlreadyExists,
    ProfileDisabled,
    ProfileNotFound,
)
from helpers import make_profile


def test_create_and_list(pm) -> None:
    created = make_profile(pm, "account_a", 9501)
    assert created.name == "account_a"
    assert Path(created.user_data_path).is_dir()
    profiles = pm.list_profiles()
    assert [p.id for p in profiles] == ["account_a"]
    assert pm.get_profile("account_a").port == 9501


def test_get_missing_profile_raises(pm) -> None:
    with pytest.raises(ProfileNotFound):
        pm.get_profile("nobody")


def test_duplicate_id_rejected(pm) -> None:
    make_profile(pm, "account_a", 9501)
    with pytest.raises(ProfileAlreadyExists):
        make_profile(pm, "account_a", 9502)


def test_duplicate_port_rejected(pm) -> None:
    make_profile(pm, "account_a", 9501)
    with pytest.raises(BrowserAgentError) as exc:
        make_profile(pm, "account_b", 9501)
    assert "9501" in str(exc.value)


@pytest.mark.parametrize("bad_id", ["1abc!", "a b", "", "-leading"])
def test_invalid_profile_id_rejected(pm, bad_id: str) -> None:
    with pytest.raises(ValidationError):
        make_profile(pm, bad_id, 9501)


@pytest.mark.parametrize("bad_port", [80, 70000])
def test_invalid_port_rejected(pm, bad_port: int) -> None:
    with pytest.raises(ValidationError):
        make_profile(pm, "account_a", bad_port)


def test_profiles_are_not_prestarted(pm, fake_factory) -> None:
    make_profile(pm, "account_a", 9501)
    make_profile(pm, "account_b", 9502)

    assert fake_factory.calls == []
    assert all(pm.get_profile_status(p.id).status == ProfileStatus.STOPPED for p in pm.list_profiles())
    assert fake_factory.calls == []


def test_start_profile_and_status(pm, fake_factory) -> None:
    profile = make_profile(pm, "account_a", 9501)
    status = pm.start_profile("account_a")

    assert status.status == ProfileStatus.RUNNING
    assert status.connected is True
    assert status.port == 9501
    assert status.debug_url.endswith(":9501")
    assert status.pid is not None
    assert len(fake_factory.calls) == 1
    options = fake_factory.calls[0]
    assert str(options.address).endswith(":9501")
    assert Path(options.user_data_path) == Path(profile.user_data_path)

    assert pm.get_profile_status("account_a").status == ProfileStatus.RUNNING


def test_start_is_idempotent(pm, fake_factory) -> None:
    make_profile(pm, "account_a", 9501)
    first = pm.start_profile("account_a")
    second = pm.start_profile("account_a")

    assert first.pid == second.pid
    assert len(fake_factory.calls) == 1


def test_disabled_profile_cannot_start(pm, fake_factory) -> None:
    make_profile(pm, "account_a", 9501, enabled=False)
    with pytest.raises(ProfileDisabled):
        pm.start_profile("account_a")
    assert fake_factory.calls == []


def test_stop_keeps_user_data_dir(pm) -> None:
    profile = make_profile(pm, "account_a", 9501)
    pm.start_profile("account_a")
    status = pm.stop_profile("account_a")

    assert status.status == ProfileStatus.STOPPED
    assert Path(profile.user_data_path).is_dir()
    assert pm.get_profile_status("account_a").status == ProfileStatus.STOPPED


def test_port_occupied_refuses_to_start(pm, monkeypatch) -> None:
    make_profile(pm, "account_a", 9501)
    monkeypatch.setattr(pm_module, "_port_in_use", lambda *a, **kw: True)
    monkeypatch.setattr(pm, "_find_profile_process", lambda *a, **kw: None)

    with pytest.raises(PortAlreadyInUse):
        pm.start_profile("account_a")


def test_two_profiles_are_independent(pm, fake_factory) -> None:
    a = make_profile(pm, "account_a", 9501)
    b = make_profile(pm, "account_b", 9502)

    sa = pm.start_profile("account_a")
    sb = pm.start_profile("account_b")

    assert (sa.port, sb.port) == (9501, 9502)
    assert sa.pid != sb.pid
    assert a.user_data_path != b.user_data_path
    assert len(fake_factory.calls) == 2


def test_seed_profiles_from_file(tmp_settings, fake_factory, tmp_path: Path) -> None:
    seed = tmp_path / "profiles.json"
    seed.write_text(
        json.dumps(
            [
                {"id": "seed_a", "name": "A", "port": 29601, "enabled": True},
                {"id": "seed_b", "name": "B", "port": 29602, "enabled": True},
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    from app.managers.profile_manager import ProfileManager

    manager = ProfileManager(tmp_settings, browser_factory=fake_factory, seed_path=seed)
    try:
        assert [p.id for p in manager.list_profiles()] == ["seed_a", "seed_b"]
        assert fake_factory.calls == []
    finally:
        manager.shutdown(close_browsers=True)


def test_build_options_uses_independent_port_and_dir(pm) -> None:
    profile = make_profile(pm, "account_a", 9511)
    options = pm.build_options(profile)
    assert str(options.address).endswith(":9511")
    assert Path(options.user_data_path) == Path(profile.user_data_path)


# ---------------------------- P0：强杀顺序 ----------------------------
def test_force_kill_keeps_lock_until_process_gone(pm, monkeypatch) -> None:
    """强杀时必须先置 STOPPING、保留会话与目录锁，确认进程退出后才释放。"""
    import app.managers.profile_manager as profile_module

    make_profile(pm, "account_a", 29701)
    pm.start_profile("account_a")
    session = pm._sessions["account_a"]
    observed = {}

    def fake_kill(pid: int) -> None:
        observed["state"] = session.state.value
        observed["session_kept"] = pm._sessions.get("account_a") is session
        observed["lock_held"] = session.lock_handle is not None

    monkeypatch.setattr(profile_module, "_kill_process_tree", fake_kill)
    monkeypatch.setattr(profile_module, "_wait_process_gone", lambda pid, timeout=10.0: True)
    monkeypatch.setattr(pm, "_is_profile_browser", lambda pid, prof: True)

    status = pm.force_kill("account_a")

    assert observed == {"state": "STOPPING", "session_kept": True, "lock_held": True}
    assert pm._sessions.get("account_a") is None
    assert status.status.value in ("STOPPED", "ERROR")


def test_force_kill_isolates_when_process_survives(pm, monkeypatch) -> None:
    """进程杀不掉时必须保留目录锁并拒绝新任务，直到进程真正退出。"""
    from app.utils.errors import ProfileIsolated

    make_profile(pm, "account_a", 29701)
    pm.start_profile("account_a")
    session = pm._sessions["account_a"]

    monkeypatch.setattr(pm_module, "_kill_process_tree", lambda pid: None)
    monkeypatch.setattr(pm_module, "_wait_process_gone", lambda pid, timeout=10.0: False)
    monkeypatch.setattr(pm, "_is_profile_browser", lambda pid, prof: True)
    monkeypatch.setattr(pm, "_find_profile_process", lambda prof: object())

    status = pm.force_kill("account_a")

    assert status.status.value == "STOPPING"
    assert pm._sessions.get("account_a") is session
    assert session.lock_handle is not None
    assert session.pid is not None
    assert "隔离" in (session.last_error or "")

    # 隔离期间不允许启动新浏览器
    with pytest.raises(ProfileIsolated):
        pm.start_profile("account_a")

    # 进程自行退出后，下一次启动自动解除隔离
    monkeypatch.setattr(pm_module, "_wait_process_gone", lambda pid, timeout=10.0: True)
    monkeypatch.setattr(pm, "_find_profile_process", lambda prof: None)
    restarted = pm.start_profile("account_a")
    assert restarted.status.value == "RUNNING"
    assert session.lock_handle is not None


def test_force_kill_without_session_waits_for_found_pid(pm, monkeypatch) -> None:
    """没有会话时也必须等待「实际找到并终止」的 pid，而不是 None。"""
    from types import SimpleNamespace

    make_profile(pm, "account_a", 29701)
    waited: list = []
    killed: list[int] = []

    monkeypatch.setattr(pm, "_find_profile_process", lambda prof: SimpleNamespace(pid=4321))
    monkeypatch.setattr(pm_module, "_kill_process_tree", lambda pid: killed.append(pid))
    monkeypatch.setattr(
        pm_module, "_wait_process_gone", lambda pid, timeout=10.0: waited.append(pid) or True
    )

    pm.force_kill("account_a")

    assert killed == [4321]
    assert waited == [4321]


def test_stop_profile_keeps_lock_when_process_survives(pm, monkeypatch) -> None:
    """正常停止路径同样不能被绕过：进程没退出就保留锁。"""
    from app.utils.errors import ProfileIsolated

    make_profile(pm, "account_a", 29701)
    pm.start_profile("account_a")
    session = pm._sessions["account_a"]

    monkeypatch.setattr(pm_module, "_wait_process_gone", lambda pid, timeout=10.0: False)

    with pytest.raises(ProfileIsolated):
        pm.stop_profile("account_a")

    assert pm._sessions.get("account_a") is session
    assert session.lock_handle is not None
    assert session.state.value == "STOPPING"

# ---------------------------- P1：启动时清理残留锁 ----------------------------
def test_stale_chrome_lockfile_is_removed(pm, monkeypatch) -> None:
    """硬杀后残留的 lockfile 会让新 Chrome 直接退出，启动前必须清掉。"""
    make_profile(pm, "account_a", 29701)
    base = Path(pm.get_profile("account_a").user_data_path)
    (base / "lockfile").write_text("12345", encoding="utf-8")
    monkeypatch.setattr(pm, "_find_profile_process", lambda profile: None)

    pm.start_profile("account_a")

    assert not (base / "lockfile").exists()
