"""真实浏览器集成测试（默认跳过）。

运行方式：
    cd backend
    BROWSER_AGENT_LIVE=1 python -m pytest tests/test_live_profiles.py -v

覆盖：两个独立 Profile 的并发启动、页面打开、Workflow 复用、
      登录态（localStorage）在关闭/重启后保留、关闭后进程回收。
"""

from __future__ import annotations

import os
import threading
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core.config import Settings
from app.executor.drission_executor import DrissionExecutor
from app.managers.profile_manager import ProfileManager
from app.models.profile import ProfileStatus

pytestmark = pytest.mark.skipif(
    os.environ.get("BROWSER_AGENT_LIVE") != "1",
    reason="需要真实 Chrome：设置 BROWSER_AGENT_LIVE=1 后运行",
)

PAGE_HTML = (
    "<!doctype html><html><head><meta charset='utf-8'><title>BA Live</title></head>"
    "<body><h1>hello ba</h1></body></html>"
).encode("utf-8")

ORDERS_HTML = (
    "<!doctype html><html><head><meta charset='utf-8'><title>订单管理</title></head><body>"
    "<table><thead><tr><th>日期</th><th>订单号</th><th>金额</th></tr></thead><tbody>"
    "<tr><td>2026-11-25</td><td>ORD-1</td><td>10.00</td></tr>"
    "<tr><td>2026-11-26</td><td>ORD-2</td><td>20.00</td></tr>"
    "<tr><td>2026-11-27</td><td>ORD-3</td><td>30.00</td></tr>"
    "</tbody></table></body></html>"
).encode("utf-8")


@pytest.fixture(scope="module")
def web_server():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            body = ORDERS_HTML if self.path.startswith("/orders") else PAGE_HTML
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):  # 静默
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/"
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture(scope="module")
def live(tmp_path_factory, web_server):
    base = tmp_path_factory.mktemp("live")
    settings = Settings()
    settings.storage.database = str(base / "data" / "live.db")
    settings.storage.logs = str(base / "logs")
    settings.storage.downloads = str(base / "downloads")
    settings.storage.screenshots = str(base / "screenshots")
    settings.storage.profiles = str(base / "profiles")
    settings.browser.headless = os.environ.get("BROWSER_AGENT_LIVE_HEADLESS") == "1"
    settings.browser.keep_alive = True
    settings.ensure_directories()

    pm = ProfileManager(settings, seed_path=base / "no_seed.json")
    pm.create_profile({"id": "live_a", "name": "Live A", "port": int(os.environ.get("BA_PORT_A", "9301"))})
    pm.create_profile({"id": "live_b", "name": "Live B", "port": int(os.environ.get("BA_PORT_B", "9302"))})
    executor = DrissionExecutor(pm, settings, lock_timeout=30)

    ctx = SimpleNamespace(pm=pm, executor=executor, settings=settings, url=web_server)
    try:
        yield ctx
    finally:
        pm.shutdown(close_browsers=True)


def test_start_two_independent_profiles(live) -> None:
    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(live.pm.start_profile, ["live_a", "live_b"]))

    for st in statuses:
        assert st.status == ProfileStatus.RUNNING
        assert st.connected is True
        assert st.pid is not None
    assert statuses[0].port != statuses[1].port
    assert statuses[0].pid != statuses[1].pid
    assert statuses[0].user_data_path != statuses[1].user_data_path

    for st in statuses:
        profile_dir = Path(st.user_data_path)
        assert profile_dir.is_dir()
        # Chrome 已在独立目录中初始化默认配置
        assert (profile_dir / "Default").is_dir()


def test_same_workflow_runs_on_both_profiles(live) -> None:
    def workflow(tab, params, context):
        tab.get(params["url"])
        return {
            "success": True,
            "profile": context.profile_id,
            "title": tab.title,
            "heading": tab.ele("tag:h1").text,
        }

    results = []
    for profile_id in ("live_a", "live_b"):
        ctx = live.executor.create_context(f"live_{profile_id}", profile_id, {"url": live.url}, "live/page")
        results.append(live.executor.execute(profile_id, workflow, {"url": live.url}, context=ctx))

    assert {r["profile"] for r in results} == {"live_a", "live_b"}
    assert all(r["title"] == "BA Live" for r in results)
    assert all(r["heading"] == "hello ba" for r in results)


def test_login_state_survives_browser_restart(live) -> None:
    def write_marker():
        browser = live.pm.get_browser("live_a")
        tab = browser.new_tab(live.url)
        tab.wait.doc_loaded(timeout=10)
        tab.run_js("localStorage.setItem('ba_marker', 'kept')")
        return tab.run_js("return localStorage.getItem('ba_marker')")

    assert live.pm.run_in_profile_thread("live_a", write_marker) == "kept"

    profile = live.pm.get_profile("live_a")
    live.pm.stop_profile("live_a")
    assert live.pm.get_profile_status("live_a").status == ProfileStatus.STOPPED
    # 关闭浏览器必须保留用户数据目录
    assert Path(profile.user_data_path).is_dir()

    live.pm.start_profile("live_a")

    def read_marker():
        browser = live.pm.get_browser("live_a")
        tab = browser.new_tab(live.url)
        tab.wait.doc_loaded(timeout=10)
        return tab.run_js("return localStorage.getItem('ba_marker')")

    assert live.pm.run_in_profile_thread("live_a", read_marker) == "kept"


def test_example_workflow_runs_on_two_profiles(live, web_server) -> None:
    """真实示例 Workflow：同一份 ecommerce/export_orders 在两个 Profile 上执行。"""
    from app.executor.drission_executor import DrissionExecutor
    from app.managers.workflow_registry import WorkflowRegistry

    registry = WorkflowRegistry(live.settings)
    executor = DrissionExecutor(live.pm, live.settings, registry=registry, lock_timeout=30)
    assert registry.validate_workflow("ecommerce/export_orders").valid is True

    params = {"url": f"{web_server}orders", "start_date": "2026-11-26", "end_date": "2026-11-27"}
    results = [executor.execute(profile_id, "ecommerce/export_orders", dict(params)) for profile_id in ("live_a", "live_b")]

    for result in results:
        assert result["success"] is True
        assert result["data"]["rows"] == 2, "应按日期过滤为 2 行"
        path = Path(result["files"][0])
        assert path.is_file()
        lines = path.read_text(encoding="utf-8-sig").strip().splitlines()
        assert lines[0].startswith("日期")
        assert len(lines) == 3


def test_stop_releases_process(live) -> None:
    for profile_id in ("live_a", "live_b"):
        status = live.pm.stop_profile(profile_id)
        assert status.status == ProfileStatus.STOPPED
        profile = live.pm.get_profile(profile_id)
        assert live.pm._find_profile_process(profile) is None
        assert Path(profile.user_data_path).is_dir()


def test_new_engine_adopts_running_browser(tmp_path, web_server) -> None:
    """模拟引擎重启：浏览器保活 + 锁释放后，新引擎应接管同一进程而不是再启一个。"""
    settings = Settings()
    settings.storage.database = str(tmp_path / "data" / "adopt.db")
    settings.storage.logs = str(tmp_path / "logs")
    settings.storage.downloads = str(tmp_path / "downloads")
    settings.storage.screenshots = str(tmp_path / "screenshots")
    settings.storage.profiles = str(tmp_path / "profiles")
    settings.browser.headless = os.environ.get("BROWSER_AGENT_LIVE_HEADLESS") == "1"
    settings.ensure_directories()
    port = int(os.environ.get("BA_PORT_ADOPT", "9305"))

    pm1 = ProfileManager(settings, seed_path=tmp_path / "no_seed.json")
    pm1.create_profile({"id": "adopt_a", "name": "Adopt A", "port": port})
    pm2 = None
    try:
        first = pm1.start_profile("adopt_a")
        pm1.shutdown(close_browsers=False)  # 引擎退出但浏览器保活

        pm2 = ProfileManager(settings, seed_path=tmp_path / "no_seed.json")
        second = pm2.start_profile("adopt_a")
        assert second.status == ProfileStatus.RUNNING
        assert second.pid == first.pid, "应接管原浏览器进程，而不是重复启动"

        def work():
            tab = pm2.get_browser("adopt_a").new_tab(web_server)
            tab.wait.doc_loaded(timeout=10)
            return tab.title

        assert pm2.run_in_profile_thread("adopt_a", work) == "BA Live"
    finally:
        for manager in (pm2, pm1):
            if manager is None:
                continue
            try:
                manager.shutdown(close_browsers=True)
            except Exception:
                pass
