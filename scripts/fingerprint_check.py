"""自动化指纹体检：用与引擎相同的启动参数开一个临时 Profile，采集常见检测点。

不依赖外网：脚本自己起一个本地页面（127.0.0.1），只用来读取浏览器暴露的属性。
用法：

    python scripts/fingerprint_check.py              # 有头模式（与引擎默认一致）
    python scripts/fingerprint_check.py --headless   # 无头模式（做对比）

结果同时打印成表格，并写入 logs/fingerprint_<时间>.json。
"""

from __future__ import annotations

import argparse
import json
import socket
import subprocess
import sys
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from DrissionPage import Chromium, ChromiumOptions  # noqa: E402

from app.utils.paths import find_chrome_executable  # noqa: E402

PAGE = """<!doctype html>
<html><head><meta charset="utf-8"><title>fingerprint</title></head>
<body><h3>fingerprint check</h3></body></html>
"""

COLLECT = r"""
(() => {
  const out = {};
  const nav = navigator;
  out.webdriver = nav.webdriver;
  out.webdriver_in = 'webdriver' in nav;
  out.ua = nav.userAgent;
  out.ua_headless = /HeadlessChrome/i.test(nav.userAgent);
  out.platform = nav.platform;
  out.languages = (nav.languages || []).join(',');
  out.hardware_concurrency = nav.hardwareConcurrency;
  out.device_memory = nav.deviceMemory;
  out.plugins = nav.plugins ? nav.plugins.length : 0;
  out.plugin_names = nav.plugins ? Array.from(nav.plugins).map(p => p.name).join(' | ') : '';
  out.mime_types = nav.mimeTypes ? nav.mimeTypes.length : 0;

  out.chrome_obj = !!window.chrome;
  out.chrome_keys = window.chrome ? Object.keys(window.chrome).join(',') : '';
  out.chrome_runtime = !!(window.chrome && window.chrome.runtime);

  out.dom_automation = ('domAutomation' in window) || ('domAutomationController' in window);
  out.cdc_keys = Object.keys(document).filter(k => /^\$?cdc_/.test(k)).join(',');
  out.webdriver_attr = document.documentElement.getAttribute('webdriver');

  out.notification_permission = (typeof Notification !== 'undefined') ? Notification.permission : 'n/a';

  const uaData = nav.userAgentData;
  out.ua_brands = uaData && uaData.brands ? uaData.brands.map(b => b.brand + '/' + b.version).join(' | ') : '';
  out.ua_platform = uaData ? uaData.platform : '';
  out.ua_mobile = uaData ? uaData.mobile : null;

  try {
    const canvas = document.createElement('canvas');
    const ctx = canvas.getContext('2d');
    ctx.textBaseline = 'top';
    ctx.font = '14px Arial';
    ctx.fillStyle = '#f60';
    ctx.fillRect(10, 10, 60, 20);
    ctx.fillStyle = '#069';
    ctx.fillText('fingerprint-check', 12, 12);
    out.canvas_signature = canvas.toDataURL().slice(-64);
  } catch (e) { out.canvas_signature = 'error:' + e.message; }

  try {
    const gl = document.createElement('canvas').getContext('webgl');
    const info = gl.getExtension('WEBGL_debug_renderer_info');
    out.webgl_vendor = info ? gl.getParameter(info.UNMASKED_VENDOR_WEBGL) : 'no-ext';
    out.webgl_renderer = info ? gl.getParameter(info.UNMASKED_RENDERER_WEBGL) : 'no-ext';
  } catch (e) { out.webgl_vendor = 'error'; out.webgl_renderer = 'error'; }

  return out;
})()
"""


def _free_port(preferred: int | None = None) -> int:
    """优先在 2 万以上找空闲端口：本机动态端口段被改过，低端口容易被抢。"""
    candidates = [preferred] if preferred else []
    candidates += list(range(29500, 29700))
    for port in candidates:
        if not port:
            continue
        with socket.socket() as sock:
            try:
                sock.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        body = PAGE.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt: str, *args) -> None:
        pass


def run(
    headless: bool,
    plain: bool = False,
    plain_with_flag: bool = False,
    no_flag: bool = False,
    strip_defaults: bool = False,
) -> dict:
    server = ThreadingHTTPServer(("127.0.0.1", _free_port()), _Handler)
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    threading.Thread(target=server.serve_forever, daemon=True).start()

    profile_dir = ROOT / "logs" / f".fp_profile_{datetime.now():%Y%m%d%H%M%S}"
    profile_dir.mkdir(parents=True, exist_ok=True)

    if plain:
        # 裸 Chrome：不经过 DrissionPage 注入任何参数，作为「真实用户」基线
        chrome = find_chrome_executable()
        port = _free_port()
        launch_args = [
            chrome,
            f"--remote-debugging-port={port}",
            f"--user-data-dir={profile_dir}",
            "--no-first-run",
            "--no-default-browser-check",
            "--window-size=1280,900",
        ]
        if plain_with_flag:
            # 只加自动化参数，其余保持裸 Chrome，用来隔离这个 flag 的影响
            launch_args.insert(1, "--disable-blink-features=AutomationControlled")
        launch_args.append(url)
        proc = subprocess.Popen(launch_args)
        for _ in range(100):
            with socket.socket() as probe:
                if probe.connect_ex(("127.0.0.1", port)) == 0:
                    break
            time.sleep(0.1)
        browser = Chromium(f"127.0.0.1:{port}")
        try:
            page = browser.latest_tab
            page.get(url, timeout=20)
            time.sleep(0.5)
            data = page.run_js(COLLECT, as_expr=True) or {}
            page.run_js(
                "navigator.permissions.query({name:'notifications'})"
                ".then(r => { window.__permState = r.state; })"
            )
            for _ in range(20):
                state = page.run_js("window.__permState || ''", as_expr=True)
                if state:
                    data["permissions_query"] = state
                    break
                time.sleep(0.05)
            data.setdefault("permissions_query", "")
            data["headless_flag"] = headless
            data["plain_launch"] = True
        finally:
            browser.quit()
            proc.terminate()
            server.shutdown()
        return data

    options = ChromiumOptions()
    options.set_browser_path(find_chrome_executable())
    options.set_local_port(_free_port())
    options.set_user_data_path(str(profile_dir))
    options.set_argument("--no-first-run")
    options.set_argument("--no-default-browser-check")
    if strip_defaults:
        # 排查用：清掉 DrissionPage 的默认参数，看是哪一项导致差异
        for arg in list(options.arguments):
            options.remove_argument(arg)
    if not no_flag:
        # 历史参数：引擎已不再传，这里保留开关用于对照实验
        options.set_argument("--disable-blink-features=AutomationControlled")
    if not strip_defaults:
        # 与 profile_manager.build_options 保持一致：删掉 DrissionPage 写死的通知权限
        options.remove_pref_from_file("profile.default_content_setting_values.notifications")
    options.set_argument("--window-size=1280,900")
    if headless:
        options.headless(True)

    browser = Chromium(options)
    try:
        page = browser.latest_tab
        page.get(url, timeout=20)
        time.sleep(0.5)
        data = page.run_js(COLLECT, as_expr=True) or {}
        # 权限状态是异步的，单独取一次
        page.run_js(
            "navigator.permissions.query({name:'notifications'})"
            ".then(r => { window.__permState = r.state; })"
        )
        for _ in range(20):
            state = page.run_js("window.__permState || ''", as_expr=True)
            if state:
                data["permissions_query"] = state
                break
            time.sleep(0.05)
        data.setdefault("permissions_query", "")
        data["headless_flag"] = headless
        data["chrome_version"] = page.run_js("navigator.userAgent", as_expr=True)
    finally:
        browser.quit()
        server.shutdown()

    try:
        for item in profile_dir.iterdir():
            item.unlink(missing_ok=True) if item.is_file() else None
        profile_dir.rmdir()
    except OSError:
        pass
    return data


def judge(data: dict) -> list[tuple[str, str, str]]:
    """(检查项, 当前值, 判定)"""
    webdriver = data.get("webdriver")
    verdict_wd = "通过（已隐藏）" if webdriver in (False, None) else "**可疑：webdriver=true**"

    plugins = int(data.get("plugins") or 0)
    verdict_plugins = "通过" if plugins > 0 else "**可疑：插件列表为空**"

    perm = data.get("notification_permission") or ""
    verdict_perm = "通过" if perm == "default" else f"**可疑：{perm}**"

    ua = data.get("ua") or ""
    verdict_ua = "**可疑：UA 含 HeadlessChrome**" if data.get("ua_headless") else "通过"

    cdc = data.get("cdc_keys") or ""
    verdict_cdc = "通过" if not cdc else f"**高危：发现 chromedriver 痕迹 {cdc}**"

    dom_auto = "**高危：domAutomation 存在**" if data.get("dom_automation") else "通过"
    languages = data.get("languages") or ""
    verdict_lang = "通过" if languages else "**可疑：languages 为空**"
    renderer = data.get("webgl_renderer") or ""
    verdict_gl = "**可疑：软件渲染 SwiftShader**" if "SwiftShader" in renderer else "通过"

    return [
        ("navigator.webdriver", str(webdriver), verdict_wd),
        ("UA 含 HeadlessChrome", str(data.get("ua_headless")), verdict_ua),
        ("插件数量", str(plugins), verdict_plugins),
        ("Notification.permission", perm, verdict_perm),
        ("Permissions 查询", str(data.get("permissions_query")), "与上一行不一致才可疑"),
        ("window.chrome", f"{data.get('chrome_obj')} keys={data.get('chrome_keys')}", "通过（有头正常）"),
        ("chrome.runtime（扩展）", str(data.get("chrome_runtime")), "正常 Chrome 无扩展时也为 false"),
        ("domAutomation", str(data.get("dom_automation")), dom_auto),
        ("chromedriver cdc 痕迹", cdc or "(无)", verdict_cdc),
        ("html[webdriver] 属性", str(data.get("webdriver_attr")), "通过（应为 None）"),
        ("languages", languages, verdict_lang),
        ("hardwareConcurrency", str(data.get("hardware_concurrency")), "参考值"),
        ("WebGL renderer", renderer, verdict_gl),
        ("UA-CH 品牌", str(data.get("ua_brands")), "参考值"),
        ("UA-CH 平台", str(data.get("ua_platform")), "参考值"),
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description="自动化指纹体检")
    parser.add_argument("--headless", action="store_true", help="无头模式（默认有头，与引擎一致）")
    parser.add_argument(
        "--plain",
        action="store_true",
        help="裸 Chrome 基线：不注入 DrissionPage 参数，用于对照哪项是本引擎引入的",
    )
    parser.add_argument(
        "--plain-with-flag",
        action="store_true",
        help="裸 Chrome + 仅自动化 flag，用于隔离该参数的影响",
    )
    parser.add_argument("--no-flag", action="store_true", help="引擎参数但不加自动化 flag")
    parser.add_argument("--strip-defaults", action="store_true", help="排查：清掉 DrissionPage 默认参数")
    args = parser.parse_args()

    plain = args.plain or args.plain_with_flag
    mode = (
        "引擎参数（无自动化 flag）"
        if args.no_flag and not plain
        else "引擎参数（清空默认）"
        if args.strip_defaults and not plain
        else "裸 Chrome + 仅自动化 flag"
        if args.plain_with_flag
        else "裸 Chrome 基线"
        if args.plain
        else ("无头" if args.headless else "有头（与引擎一致）")
    )
    print(f"启动 Chrome（{mode}）…")
    data = run(
        args.headless,
        plain,
        args.plain_with_flag,
        no_flag=args.no_flag,
        strip_defaults=args.strip_defaults,
    )

    print("\n=== 指纹体检结果 ===")
    rows = judge(data)
    width = max(len(row[0]) for row in rows)
    for label, value, verdict in rows:
        print(f"{label.ljust(width)}  {value[:60].ljust(60)}  {verdict}")

    signature = data.get("canvas_signature") or ""
    import hashlib as _hashlib

    data["canvas_hash"] = _hashlib.sha256(signature.encode()).hexdigest()[:16] if signature else ""
    out_dir = ROOT / "logs"
    out_dir.mkdir(exist_ok=True)
    out_file = out_dir / f"fingerprint_{datetime.now():%Y%m%d_%H%M%S}.json"
    out_file.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n原始数据：{out_file}")
    print("canvas 指纹 hash：", data.get("canvas_hash"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
