from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _load_tray():
    spec = importlib.util.spec_from_file_location("ba_tray", ROOT / "scripts" / "tray.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_watch_state_keeps_external_service_running() -> None:
    """外部启动的服务（健康但不由托盘管理）在持续监控下必须仍显示运行中。"""
    tray = _load_tray()
    assert tray.watch_state(healthy=True, alive=False) == "running"
    assert tray.watch_state(healthy=True, alive=True) == "running"
    assert tray.watch_state(healthy=False, alive=True) == "starting"
    assert tray.watch_state(healthy=False, alive=False) == "stopped"
