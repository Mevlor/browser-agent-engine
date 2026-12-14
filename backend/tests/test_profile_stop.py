"""关闭卡住的兜底：优雅退出超时后强制结束进程树，而不是把 Profile 留在隔离态。"""

from __future__ import annotations

import app.managers.profile_manager as pm_module
from helpers import make_profile


def test_stop_profile_kills_tree_when_process_lingers(pm, monkeypatch) -> None:
    make_profile(pm, "p_linger", 29705)
    pm.start_profile("p_linger")
    session = pm._sessions["p_linger"]  # noqa: SLF001 - 测试需要伪造 pid
    session.pid = 999_999

    calls = {"waits": 0, "killed": 0}

    def fake_wait(pid, timeout: float = 3.0) -> bool:  # noqa: ARG001
        calls["waits"] += 1
        return calls["waits"] > 1  # 第一次判定"还活着"，强杀后判定"已退出"

    def fake_kill(pid: int) -> None:
        calls["killed"] += 1

    monkeypatch.setattr(pm_module, "_wait_process_gone", fake_wait)
    monkeypatch.setattr(pm_module, "_kill_process_tree", fake_kill)

    status = pm.stop_profile("p_linger")

    assert calls["killed"] == 1, "超时后应强制结束进程树"
    assert status.status.value == "STOPPED"
