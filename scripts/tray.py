"""托盘启动器：双击启动 Browser Agent Engine，托盘图标显示运行状态。

菜单：打开管理后台 / API 文档 / 日志，启动 / 停止 / 重启服务，退出。
退出时会关闭服务子进程。图标右下角圆点：绿=运行、橙=启动中、红=停止。
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
LOG_PATH = ROOT / "logs" / "server.log"
TRAY_LOG = ROOT / "logs" / "tray.log"
CONFIG_PATH = ROOT / "config" / "settings.json"
SERVER_SCRIPT = ROOT / "scripts" / "server.py"
VENV_PYTHON = ROOT / ".venv" / "Scripts" / "python.exe"


def _log(message: str) -> None:
    try:
        TRAY_LOG.parent.mkdir(parents=True, exist_ok=True)
        with TRAY_LOG.open("a", encoding="utf-8") as handle:
            handle.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {message}\n")
    except Exception:
        pass

#: 状态点颜色
COLORS = {
    "running": (46, 125, 50),
    "starting": (245, 124, 0),
    "stopped": (176, 0, 32),
}


def _settings() -> dict:
    try:
        return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _base_url() -> str:
    server = _settings().get("server", {})
    host = server.get("host", "127.0.0.1") or "127.0.0.1"
    port = server.get("port", 9000) or 9000
    return f"http://{host}:{port}"


def make_icon(state: str) -> Any:
    from PIL import Image, ImageDraw

    image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle([2, 2, 62, 62], radius=14, fill=(27, 38, 59))
    draw.rounded_rectangle([13, 15, 51, 47], radius=4, outline=(236, 239, 241), width=3)
    draw.line([13, 25, 51, 25], fill=(236, 239, 241), width=2)
    for x in (19, 27, 35):
        draw.ellipse([x, 19, x + 4, 23], fill=(144, 202, 249))
    draw.ellipse([19, 31, 45, 41], outline=(144, 202, 249), width=2)
    color = COLORS.get(state, COLORS["stopped"])
    draw.ellipse([42, 40, 60, 58], fill=color, outline=(255, 255, 255), width=2)
    return image


def watch_state(healthy: bool, alive: bool) -> str:
    """托盘状态判定：healthy=服务可访问，alive=进程由本托盘拉起并存活。

    服务健康但不是本托盘启动的（外部启动）同样算 running，
    否则后台监控会把「外部启动」的正常服务打回「未启动」。
    """
    if healthy:
        return "running"
    return "starting" if alive else "stopped"


class EngineTray:
    def __init__(self) -> None:
        self.proc: subprocess.Popen | None = None
        self.external = False  # 端口上的服务不是本托盘拉起的，停止/重启都管不了
        self.state = "stopped"
        import pystray

        self.icon = pystray.Icon(
            "browser-agent-engine",
            icon=make_icon("stopped"),
            title="Browser Agent Engine（未启动）",
            menu=pystray.Menu(
                pystray.MenuItem("打开管理后台", self.on_open_ui, default=True),
                pystray.MenuItem("打开 API 文档", self.on_open_docs),
                pystray.MenuItem("打开日志", self.on_open_log),
                pystray.MenuItem("复制 MCP 端点", self.on_copy_mcp),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("启动服务", self.on_start),
                pystray.MenuItem("重启服务", self.on_restart),
                pystray.MenuItem("停止服务", self.on_stop),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("退出", self.on_quit),
            ),
        )
        self._watcher = threading.Thread(target=self._watch, daemon=True)

    # ---------------------------- 服务控制 ----------------------------
    def _python(self) -> str:
        return str(VENV_PYTHON if VENV_PYTHON.is_file() else "python")

    def start_server(self) -> None:
        if self._health():
            if self.proc is None or self.proc.poll() is not None:
                self.external = True
                self._set_state("running", f"Browser Agent Engine（外部启动 {_base_url()}，托盘无法停止）")
            else:
                self._set_state("running", f"Browser Agent Engine（运行中 {_base_url()}）")
            return
        self.external = False
        if self.proc is not None and self.proc.poll() is None:
            return
        self._set_state("starting", "Browser Agent Engine（启动中）")
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        handle = LOG_PATH.open("a", encoding="utf-8")
        handle.write(f"\n\n===== 托盘启动 {time.strftime('%Y-%m-%d %H:%M:%S')} =====\n")
        handle.flush()
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        python = self._python()
        _log(f"启动服务: {python} {SERVER_SCRIPT}")
        self.proc = subprocess.Popen(
            [python, str(SERVER_SCRIPT)],
            cwd=str(ROOT),
            stdout=handle,
            stderr=subprocess.STDOUT,
            creationflags=flags,
        )
        _log(f"服务进程已创建 pid={self.proc.pid}")

    def stop_server(self) -> None:
        proc = self.proc
        if proc is None or proc.poll() is not None:
            # 没有本托盘启动的进程：可能是外部启动的服务，不能冒充已停止
            if self._health():
                _log("服务由外部启动，托盘无法停止")
                try:
                    self.icon.notify(
                        "服务由外部启动，托盘无法停止；请在启动它的终端或工具里关闭", "Browser Agent Engine"
                    )
                except Exception:
                    pass
                self._set_state("running", f"Browser Agent Engine（外部启动 {_base_url()}，托盘无法停止）")
                return
            self.external = False
            self._set_state("stopped", "Browser Agent Engine（未启动）")
            return
        self.proc = None
        proc.terminate()
        try:
            proc.wait(timeout=15)
        except Exception:
            proc.kill()
        self.external = False
        self._set_state("stopped", "Browser Agent Engine（未启动）")

    def _health(self) -> bool:
        import urllib.request

        try:
            with urllib.request.urlopen(f"{_base_url()}/healthz", timeout=2) as resp:
                return resp.status == 200
        except Exception:
            return False

    def _watch(self) -> None:
        while True:
            alive = self.proc is not None and self.proc.poll() is None
            healthy = self._health()
            state = watch_state(healthy, alive)
            if state == "running":
                if alive:
                    self._set_state("running", f"Browser Agent Engine（运行中 {_base_url()}）")
                else:
                    self._set_state("running", f"Browser Agent Engine（外部启动 {_base_url()}，托盘无法停止）")
            elif state == "starting":
                self._set_state("starting", "Browser Agent Engine（启动中）")
            else:
                self._set_state("stopped", "Browser Agent Engine（未启动）")
            time.sleep(2)

    def _set_state(self, state: str, title: str) -> None:
        if state == self.state and self.icon.title == title:
            return
        self.state = state
        self.icon.icon = make_icon(state)
        self.icon.title = title

    # ---------------------------- 菜单 ----------------------------
    def on_open_ui(self, icon=None, item=None) -> None:
        webbrowser.open(_base_url())

    def on_open_docs(self, icon=None, item=None) -> None:
        webbrowser.open(f"{_base_url()}/docs")

    def on_open_log(self, icon=None, item=None) -> None:
        if LOG_PATH.is_file():
            webbrowser.open(LOG_PATH.as_uri())
        else:
            webbrowser.open((ROOT / "logs").as_uri())

    def on_copy_mcp(self, icon=None, item=None) -> None:
        endpoint = f"{_base_url()}/mcp"
        copied = False
        if sys.platform == "win32":
            try:
                subprocess.run(
                    ["powershell", "-NoProfile", "-Command", f"Set-Clipboard -Value '{endpoint}'"],
                    check=True,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
                copied = True
            except Exception:
                copied = False
        if not copied:
            self.icon.notify(f"MCP 端点：{endpoint}", "Browser Agent Engine")
        else:
            self.icon.notify("已复制", f"MCP 端点 {endpoint}")

    def on_start(self, icon=None, item=None) -> None:
        threading.Thread(target=self.start_server, daemon=True).start()

    def on_stop(self, icon=None, item=None) -> None:
        threading.Thread(target=self.stop_server, daemon=True).start()

    def on_restart(self, icon=None, item=None) -> None:
        def _restart() -> None:
            self.stop_server()
            time.sleep(1)
            self.start_server()

        threading.Thread(target=_restart, daemon=True).start()

    def on_quit(self, icon=None, item=None) -> None:
        self.stop_server()
        self.icon.stop()

    def run(self) -> None:
        self._watcher.start()
        self.start_server()
        self.icon.run()


if __name__ == "__main__":
    # 单实例：Windows 用命名互斥体（原子，无 TOCTOU），避免双击两次拉起两份服务
    _mutex_handle = None
    if sys.platform == "win32":
        import ctypes

        _mutex_handle = ctypes.windll.kernel32.CreateMutexW(
            None, False, "BrowserAgentEngineTrayMutex"
        )
        if ctypes.windll.kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
            _log("已有托盘实例在运行，本次退出")
            sys.exit(0)
    else:
        from filelock import FileLock, Timeout

        _file_lock = FileLock(str(ROOT / "data" / ".tray.lock"))
        try:
            _file_lock.acquire(timeout=0)
        except Timeout:
            _log("已有托盘实例在运行，本次退出")
            sys.exit(0)

    _log("托盘启动")
    try:
        EngineTray().run()
    except Exception as exc:  # noqa: BLE001
        import traceback

        _log(f"托盘异常退出: {exc}\n{traceback.format_exc()}")
        raise
    finally:
        _log("托盘退出")
