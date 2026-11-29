"""测试替身：模拟 DrissionPage 浏览器对象，避免单元测试拉起真实 Chrome。"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace


class FakeTab:
    def __init__(self, browser: "FakeBrowser"):
        self.browser = browser
        self.url = "about:blank"
        self.title = ""
        self.closed = False
        self.screenshot_path: str | None = None

    def get(self, url: str) -> bool:
        self.url = url
        self.title = f"title:{url}"
        # 模拟 DrissionPage：无法解析的域名返回 False
        if url and "invalid" in url:
            return False
        return True

    def close(self) -> None:
        self.closed = True
        if self in self.browser.tabs:
            self.browser.tabs.remove(self)

    def get_screenshot(self, path: str | None = None, **kwargs):
        Path(path).write_bytes(b"\x89PNG\r\n\x1a\nfake")
        self.screenshot_path = path
        return path

    def ele(self, locator: str, **kwargs):
        raise RuntimeError("fake tab 没有真实 DOM")


class FakeBrowser:
    instances: list["FakeBrowser"] = []

    def __init__(self, options=None):
        self.options = options
        self.process_id = 20000 + len(FakeBrowser.instances)
        self.states = SimpleNamespace(is_alive=True, is_existed=True, is_headless=False)
        self.closed = False
        self.tabs: list[FakeTab] = []
        FakeBrowser.instances.append(self)

    def new_tab(self, url: str | None = None) -> FakeTab:
        tab = FakeTab(self)
        if url:
            tab.get(url)
        self.tabs.append(tab)
        return tab

    @property
    def latest_tab(self) -> FakeTab | None:
        return self.tabs[-1] if self.tabs else None

    def quit(self, timeout: int = 5, force: bool = False) -> None:
        self.closed = True
        self.states.is_alive = False
        self.tabs.clear()


class FakeBrowserFactory:
    def __init__(self) -> None:
        self.calls: list = []
        self.browsers: list[FakeBrowser] = []

    def __call__(self, options) -> FakeBrowser:
        self.calls.append(options)
        browser = FakeBrowser(options)
        self.browsers.append(browser)
        return browser

    def reset(self) -> None:
        self.calls.clear()
        self.browsers.clear()
        FakeBrowser.instances.clear()
