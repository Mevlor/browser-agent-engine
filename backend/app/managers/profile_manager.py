"""Profile Manager：浏览器身份与生命周期管理。

职责边界：
- 只负责 Profile 的增查、浏览器启动/连接/关闭、运行状态检测；
- 不感知任何业务逻辑，不加载 Workflow；
- 不预启动任何 Profile，只有调用 start_profile / get_browser 时才启动；
- 同一 Profile 的所有浏览器操作固定在专属线程中串行执行，避免多线程同时操作同一浏览器。
"""

from __future__ import annotations

import sys

import json
import os
import queue
import socket
import threading
import time
import urllib.request
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FuturesTimeout
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator

import psutil
from DrissionPage import Chromium, ChromiumOptions

try:  # DrissionPage 的启动等待时长是全局配置，按 settings 同步
    from DrissionPage._functions.settings import Settings as _DrissionSettings
except Exception:  # pragma: no cover - 版本变化时退回默认 30s
    _DrissionSettings = None

from filelock import FileLock
from filelock import Timeout as FileLockTimeout
from loguru import logger
from sqlalchemy import func, select

from ..core.config import Settings
from ..database.database import Database
from ..database.models import ProfileRecord
from ..models.profile import ProfileConfig, ProfileCreate, ProfileRuntimeStatus, ProfileStatus
from ..utils.errors import (
    BrowserAgentError,
    BrowserNotRunning,
    BrowserStartError,
    PortAlreadyInUse,
    ProfileAlreadyExists,
    ProfileConflict,
    ProfileDisabled,
    ProfileInUse,
    ProfileIsolated,
    ProfileNotFound,
    TaskLockTimeout,
)
from ..utils.paths import CONFIG_DIR, ensure_dir, find_chrome_executable, resolve_path

BrowserFactory = Callable[[ChromiumOptions], Chromium]

LOCK_FILE_NAME = ".engine.lock"
#: 端口探测在部分机器上对「已关闭端口」不会立刻返回 RST，必须靠超时结束，
#: 因此给状态查询加一个极短 TTL 缓存，避免一次请求内重复探测。
STATUS_CACHE_TTL = 1.0
#: 进程索引缓存：一次扫描服务所有 Profile，避免逐个 process_iter（列表页常见 N×全量扫描）
PROCESS_INDEX_TTL = 2.0
#: 监听端口索引缓存：单端口 connect 对闭端口会被拖满超时（~150ms/个），批量读取必须避开
PORT_INDEX_TTL = 2.0


# ---------------------------- 运行时辅助 ----------------------------
def _port_in_use(port: int, host: str = "127.0.0.1", timeout: float = 0.15) -> bool:
    """端口是否已被占用：存在监听服务，或 Chrome 将无法绑定。

    两段探测缺一不可：
    - connect 发现有监听（可能是待接管的历史浏览器）；
    - bind 按 Chrome 调试端口的真实绑定地址（127.0.0.1）探测，能发现
      「别的程序的连接把该端口当临时源端口占用」这种 connect 看不见的占用
      （此时 Chrome 会静默放弃调试端口，之后只报连接失败）。
    注意 bind 不能用通配地址：Windows 上 0.0.0.0 绑定与已存在的
    127.0.0.1 监听可以共存，会把正在运行的浏览器误判为空闲。
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        if sock.connect_ex((host, port)) == 0:
            return True
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind((host, port))
    except OSError:
        return True
    return False


def _debug_port_ready(port: int, timeout: float = 1.5) -> bool:
    """调试端口是否返回合法的 Chrome DevTools 信息。"""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f"http://127.0.0.1:{port}/json/version", timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="ignore")
            return resp.status == 200 and "webSocketDebuggerUrl" in body
    except Exception:
        return False


def _launch_browser(options: ChromiumOptions) -> Chromium:
    return Chromium(options)


@dataclass
class _ProfileSession:
    profile: ProfileConfig
    state: ProfileStatus = ProfileStatus.STOPPED
    browser: Chromium | None = None
    pid: int | None = None
    lock_handle: FileLock | None = None
    last_error: str | None = None
    current_task_id: str | None = None
    #: 人工启动（API/MCP）的会话：任务结束不自动关闭，避免打断正在看的人
    manual: bool = False
    thread_id: int | None = None
    task_lock: threading.Lock = field(default_factory=threading.Lock)
    pool: "_ProfileWorker" = field(init=False)

    def __post_init__(self) -> None:
        # 每个 Profile 一个专属线程：浏览器对象只在该线程内创建和操作
        self.pool = _ProfileWorker(self)

    def _mark_thread(self) -> None:
        self.thread_id = threading.get_ident()


class _ProfileWorker:
    """Profile 专属执行线程（守护线程 + 队列）。

    故意不用 ThreadPoolExecutor：Workflow 卡死时，ThreadPoolExecutor 的线程会被
    `concurrent.futures` 的 atexit 钩子 join，导致整个进程无法退出。守护线程不会阻塞退出，
    卡住的线程可以在任务被放弃后随进程结束。
    """

    def __init__(self, session: _ProfileSession):
        self._session = session
        self._queue: queue.Queue = queue.Queue()
        self._thread = threading.Thread(
            target=self._run, name=f"profile-{session.profile.id}", daemon=True
        )
        self._thread.start()

    def submit(self, func: Callable[..., Any], *args: Any) -> Future:
        future: Future = Future()
        self._queue.put((future, func, args))
        return future

    def is_alive(self) -> bool:
        return self._thread.is_alive()

    def _run(self) -> None:
        self._session._mark_thread()
        while True:
            item = self._queue.get()
            if item is None:
                return
            future, func, args = item
            if not future.set_running_or_notify_cancel():
                continue
            try:
                future.set_result(func(*args))
            except BaseException as exc:  # 异常需要原样传回调用线程
                future.set_exception(exc)

    def shutdown(self, wait: bool = False, cancel_futures: bool = False) -> None:
        if cancel_futures:
            while True:
                try:
                    item = self._queue.get_nowait()
                except queue.Empty:
                    break
                if item is not None:
                    item[0].cancel()
        self._queue.put(None)
        if wait:
            self._thread.join(timeout=5)


def _to_config(record: ProfileRecord) -> ProfileConfig:
    return ProfileConfig(
        id=record.id,
        name=record.name,
        port=record.port,
        user_data_path=record.user_data_path,
        enabled=record.enabled,
        created_at=record.created_at,
    )


class ProfileManager:
    def __init__(
        self,
        settings: Settings,
        database: Database | None = None,
        browser_factory: BrowserFactory | None = None,
        seed_path: str | Path | None = None,
    ):
        self.settings = settings
        self._log = logger.bind(module="profile_manager")
        self.db = database or Database(settings.database_path)
        self.db.init_schema()
        if _DrissionSettings is not None:
            _DrissionSettings.browser_connect_timeout = max(5, int(settings.browser.launch_timeout))
        self._browser_factory: BrowserFactory = browser_factory or _launch_browser
        self._sessions: dict[str, _ProfileSession] = {}
        self._status_cache: dict[str, tuple[float, ProfileRuntimeStatus]] = {}
        self._process_index_cache: tuple[float, dict[str, psutil.Process]] | None = None
        self._port_index_cache: tuple[float, set[int] | None] | None = None
        self._guard = threading.RLock()
        self._seed_profiles(seed_path)

    # ---------------------------- 查询 ----------------------------
    def list_profiles(self) -> list[ProfileConfig]:
        with self.db.session() as session:
            records = session.scalars(select(ProfileRecord).order_by(ProfileRecord.id)).all()
            return [_to_config(r) for r in records]

    def get_profile(self, profile_id: str) -> ProfileConfig:
        with self.db.session() as session:
            record = session.get(ProfileRecord, profile_id)
            if record is None:
                raise ProfileNotFound(profile_id)
            return _to_config(record)

    def get_profile_status(self, profile_id: str, *, quick: bool = False) -> ProfileRuntimeStatus:
        """读取 Profile 状态。

        quick=True 供列表/总览使用：不做任何 HTTP 探测（调试端口确认、存活兜底），
        只用会话状态 + 进程索引——列表每行都可能触发 1.5s 探测超时，批量读取必须便宜。
        """
        # 快速与完整结果分开缓存：quick 的乐观结论不能喂给详情/操作类调用
        cache_key = (profile_id, quick)
        cached = self._status_cache.get(cache_key)
        if cached is not None and (time.monotonic() - cached[0]) < STATUS_CACHE_TTL:
            return cached[1]
        status = self._read_profile_status(profile_id, quick=quick)
        self._status_cache[cache_key] = (time.monotonic(), status)
        return status

    def _invalidate_status(self, profile_id: str) -> None:
        self._status_cache.pop((profile_id, True), None)
        self._status_cache.pop((profile_id, False), None)
        self._process_index_cache = None
        self._port_index_cache = None

    def _read_profile_status(self, profile_id: str, *, quick: bool = False) -> ProfileRuntimeStatus:
        profile = self.get_profile(profile_id)
        session = self._sessions.get(profile_id)

        if session is not None:
            # 状态读取不能碰 Chromium（浏览器对象归专属线程所有）：只看会话自身的状态，
            # 句柄都没了才算明确异常；真正的探活由执行路径 probe_session 在专属线程里做。
            if session.state == ProfileStatus.RUNNING and session.browser is None:
                with self._guard:
                    session.state = ProfileStatus.ERROR
                    session.last_error = session.last_error or "浏览器进程已退出"
            return self._status_of(profile, session)

        # 引擎未管理该 Profile，但可能存在历史浏览器进程（服务重启 / 手动启动）
        if self._port_seems_open(profile.port):
            proc = self._find_profile_process(profile)
            if proc is not None and (quick or _debug_port_ready(profile.port)):
                return ProfileRuntimeStatus(
                    profile_id=profile.id,
                    name=profile.name,
                    status=ProfileStatus.RUNNING,
                    port=profile.port,
                    user_data_path=profile.user_data_path,
                    pid=proc.pid,
                    connected=True,
                    debug_url=f"http://127.0.0.1:{profile.port}",
                )
        return ProfileRuntimeStatus(
            profile_id=profile.id,
            name=profile.name,
            status=ProfileStatus.STOPPED,
            port=profile.port,
            user_data_path=profile.user_data_path,
            debug_url=f"http://127.0.0.1:{profile.port}",
        )

    # ---------------------------- 创建 ----------------------------
    def create_profile(self, config: ProfileCreate | dict[str, Any]) -> ProfileConfig:
        if isinstance(config, dict):
            config = ProfileCreate(**config)

        user_data_path = (
            resolve_path(config.user_data_path)
            if config.user_data_path
            else self.settings.profiles_dir / config.id
        )
        ensure_dir(user_data_path)

        with self.db.session() as session:
            if session.get(ProfileRecord, config.id) is not None:
                raise ProfileAlreadyExists(config.id)
            same_port = session.scalar(select(ProfileRecord).where(ProfileRecord.port == config.port))
            if same_port is not None:
                raise BrowserAgentError(
                    f"调试端口 {config.port} 已被 Profile {same_port.id} 使用，每个 Profile 必须使用独立端口"
                )
            record = ProfileRecord(
                id=config.id,
                name=config.name or config.id,
                port=config.port,
                user_data_path=str(user_data_path),
                enabled=config.enabled,
            )
            session.add(record)
            session.flush()
            result = _to_config(record)

        self._log.info(f"创建 Profile: {result.id} (port={result.port}, dir={result.user_data_path})")
        return result

    def delete_profile(self, profile_id: str) -> ProfileConfig:
        """删除 Profile 记录；用户数据目录保留，避免误删登录态。"""
        profile = self.get_profile(profile_id)
        status = self.get_profile_status(profile_id)
        if status.status.value in ("RUNNING", "STARTING", "STOPPING"):
            raise ProfileConflict(f"请先关闭 {profile_id} 的浏览器再删除")

        with self.db.session() as session:
            record = session.get(ProfileRecord, profile_id)
            if record is None:
                raise ProfileNotFound(profile_id)
            session.delete(record)
            session.flush()

        self._invalidate_status(profile_id)
        self._log.warning(
            f"删除 Profile: {profile_id}（用户数据目录保留: {profile.user_data_path}）"
        )
        return profile

    def update_profile(
        self,
        profile_id: str,
        *,
        name: str | None = None,
        port: int | None = None,
        enabled: bool | None = None,
    ) -> ProfileConfig:
        """修改名称 / 端口 / 启用状态。ID 不可修改，改端口前必须先关闭浏览器。"""
        current = self.get_profile(profile_id)
        if port is not None and not 1024 <= int(port) <= 65535:
            raise BrowserAgentError("port 必须在 1024-65535 之间")

        if port is not None and int(port) != current.port:
            status = self.get_profile_status(profile_id)
            if status.status.value in ("RUNNING", "STARTING", "STOPPING"):
                raise ProfileConflict(f"请先关闭 {profile_id} 的浏览器再修改端口")

        with self.db.session() as session:
            record = session.get(ProfileRecord, profile_id)
            if record is None:
                raise ProfileNotFound(profile_id)
            if port is not None and int(port) != record.port:
                conflict = session.scalar(
                    select(ProfileRecord).where(
                        ProfileRecord.port == int(port), ProfileRecord.id != profile_id
                    )
                )
                if conflict is not None:
                    raise ProfileConflict(f"调试端口 {port} 已被 Profile {conflict.id} 使用")
                record.port = int(port)
            if name is not None:
                record.name = name
            if enabled is not None:
                record.enabled = bool(enabled)
            session.flush()
            updated = _to_config(record)

        self._invalidate_status(profile_id)
        self._log.info(f"更新 Profile: {profile_id} (name={updated.name}, port={updated.port}, enabled={updated.enabled})")
        return updated

    # ---------------------------- 启动 / 关闭 ----------------------------
    def start_profile(self, profile_id: str, *, manual: bool = False) -> ProfileRuntimeStatus:
        """启动浏览器。manual=True 表示人主动启动，任务结束不会被自动关闭。"""
        profile = self.get_profile(profile_id)
        if not profile.enabled:
            raise ProfileDisabled(profile_id)

        self._invalidate_status(profile_id)
        session = self._get_or_create_session(profile)
        with self._guard:
            # manual 只做「置位」：执行路径的自动启动不能把人工标记清掉，
            # 否则人工打开的浏览器会被任务结束关闭逻辑收走
            if manual:
                session.manual = True
        # 启动动作在 Profile 专属线程执行，天然避免并发重复启动
        return self._run_in_session_thread(session, self._start_in_thread, session, profile)

    def _start_in_thread(self, session: _ProfileSession, profile: ProfileConfig) -> ProfileRuntimeStatus:
        if session.state == ProfileStatus.STOPPING:
            # 上一次强杀没能确认进程退出：进程已消失就解除隔离，否则明确拒绝启动
            if not self._stopping_process_gone(session, profile):
                raise ProfileIsolated(profile.id, session.last_error or "浏览器进程仍未退出")
            self._release_lock(session)
            session.browser = None
            session.pid = None
            session.state = ProfileStatus.STOPPED
            session.last_error = None
            self._log.info(f"Profile {profile.id} 的遗留进程已退出，隔离解除")

        if session.state == ProfileStatus.RUNNING and self._session_alive(session):
            return self._status_of(profile, session)

        # 上一步残留的浏览器对象先关掉，避免句柄泄漏
        if session.browser is not None:
            self._close_browser_quietly(session)
        session.last_error = None
        session.state = ProfileStatus.STARTING

        # 1) 同一 Profile 目录只允许一个引擎实例管理（引擎崩溃时锁由操作系统自动释放）
        lock = FileLock(str(Path(profile.user_data_path) / LOCK_FILE_NAME))
        try:
            lock.acquire(timeout=0)
        except FileLockTimeout as exc:
            session.state = ProfileStatus.ERROR
            session.last_error = "Profile 目录已被其他引擎实例锁定"
            raise ProfileInUse(profile.id) from exc
        session.lock_handle = lock

        # 2) 端口有监听 → 先确认是不是本 Profile 的浏览器：是则接管，不是则拒绝启动
        if _port_in_use(profile.port):
            proc = self._find_profile_process(profile)
            if proc is not None:
                try:
                    browser = Chromium(f"127.0.0.1:{profile.port}")
                    _ = browser.states.is_alive  # 触发一次连接校验
                    session.browser = browser
                    session.pid = getattr(browser, "process_id", None) or proc.pid
                    session.state = ProfileStatus.RUNNING
                    self._log.info(f"接管已运行的浏览器: {profile.id} (pid={session.pid}, port={profile.port})")
                    return self._status_of(profile, session)
                except Exception as exc:
                    self._log.warning(f"Profile {profile.id} 存在残留进程但无法接管: {exc}")

            # 端口被其他程序占用 → 绝不盲目连接
            self._release_lock(session)
            session.state = ProfileStatus.ERROR
            session.last_error = (
                f"端口 {profile.port} 已被占用（可能是其他程序的临时连接抢占了该端口，"
                "稍后重试，或把 Profile 调试端口改到动态端口范围之外）"
            )
            raise PortAlreadyInUse(profile.port)

        # 3) 启动浏览器
        try:
            ensure_dir(profile.user_data_path)
            # 硬杀（超时/崩溃）后 Chrome 可能残留 lockfile，进程已不在时必须清掉再启动
            self._clear_stale_locks(profile)
            options = self.build_options(profile)
            browser = self._browser_factory(options)
            session.browser = browser
            session.pid = getattr(browser, "process_id", None)
            session.state = ProfileStatus.RUNNING
        except Exception as exc:
            self._release_lock(session)
            session.state = ProfileStatus.ERROR
            session.last_error = str(exc)
            self._log.error(f"Profile {profile.id} 启动失败: {exc}")
            raise BrowserStartError(profile.id, profile.port, str(exc)) from exc

        self._log.info(f"启动浏览器: {profile.id} (port={profile.port}, pid={session.pid})")
        return self._status_of(profile, session)

    def _clear_stale_locks(self, profile: ProfileConfig) -> None:
        """清理 Chrome 残留的锁文件。

        只有在确认该 Profile 没有存活浏览器进程时才动手：硬杀/崩溃会留下
        `lockfile`（POSIX 还有 Singleton*），新实例看到它会直接退出。
        """
        base = Path(profile.user_data_path)
        candidates = [
            base / name
            for name in ("lockfile", "SingletonLock", "SingletonSocket", "SingletonCookie")
        ]
        # 绝大多数启动没有锁文件：先做廉价判断，避免每次启动都全量扫描进程（本机需要数秒）
        if not any(path.is_symlink() or path.exists() for path in candidates):
            return
        if self._find_profile_process(profile) is not None:
            return
        for path in candidates:
            try:
                if path.is_symlink() or path.exists():
                    path.unlink()
                    self._log.warning(f"清理残留锁文件: {path}")
            except OSError as exc:
                self._log.warning(f"清理锁文件失败 {path}: {exc}")

    def close_after_task(self, profile_id: str) -> bool:
        """任务结束后按配置关闭浏览器，释放内存。返回是否真的关闭。

        - 开关关闭（默认）或 Profile 本来没跑：什么都不做；
        - 人工启动的会话（manual）跳过，避免打断正在看页面的人；
        - 关闭走 stop_profile（优雅退出 + 杀进程树 + 释放目录锁），登录态留在 user_data_dir。
        """
        if not self.settings.browser.close_after_task:
            return False
        with self._guard:
            session = self._sessions.get(profile_id)
            manual = session.manual if session is not None else False
        if session is None or session.state != ProfileStatus.RUNNING:
            return False
        if manual:
            self._log.info(f"Profile {profile_id} 由人工启动，任务结束不自动关闭")
            return False
        try:
            self.stop_profile(profile_id)
            self._log.info(f"任务结束，已关闭 Profile {profile_id} 的浏览器（close_after_task）")
            return True
        except Exception as exc:
            self._log.warning(f"任务结束关闭 Profile {profile_id} 失败: {exc}")
            return False

    def stop_profile(self, profile_id: str) -> ProfileRuntimeStatus:
        profile = self.get_profile(profile_id)
        self._invalidate_status(profile_id)

        with self._guard:
            session = self._sessions.get(profile_id)

        if session is None:
            self._stop_external_process(profile)
            return self.get_profile_status(profile_id)

        session.state = ProfileStatus.STOPPING
        session.manual = False
        error: Exception | None = None
        try:
            self._run_in_session_thread(session, self._close_browser_in_thread, session)
        except Exception as exc:  # 线程池已退出等异常，先记下，进程判定后再决定是否收尾
            error = exc

        # 进程没退出就不能释放目录锁：否则新 Chrome 会和正在退出的旧进程抢同一个 user_data_path
        if session.pid and not _wait_process_gone(session.pid, timeout=3.0):
            # 优雅退出超时：Chrome 有时会留下僵尸主进程或子进程（多开同时关闭时更常见），
            # 直接结束进程树再判定，避免 Profile 卡在隔离态只能重启引擎。
            self._log.warning(
                f"关闭 {profile_id} 时进程 {session.pid} 未在 3s 内退出，改为强制结束进程树"
            )
            _kill_process_tree(session.pid)
            if not _wait_process_gone(session.pid, timeout=5.0):
                session.last_error = (
                    f"浏览器进程 {session.pid} 未在 8s 内退出（已尝试强制结束），Profile 保持隔离"
                    "；请点「强制停止」或手动结束该进程"
                )
                self._log.error(f"关闭 {profile_id} 时进程 {session.pid} 仍未退出，保留目录锁")
                raise ProfileIsolated(profile_id, session.last_error)
            session.last_error = "浏览器进程未响应正常关闭，已强制结束进程树"

        self._finalize_session(session)
        if error is not None:
            raise error

        self._log.info(f"关闭浏览器: {profile_id}")
        return self.get_profile_status(profile_id)

    def _close_browser_in_thread(self, session: _ProfileSession) -> None:
        browser = session.browser
        if browser is None:
            return
        try:
            browser.quit(timeout=10, force=False)
        except Exception as exc:
            self._log.warning(f"正常关闭失败，尝试强制关闭: {exc}")
            try:
                browser.quit(timeout=5, force=True)
            except Exception as exc2:
                self._log.error(f"强制关闭失败，终止进程: {exc2}")
                if session.pid:
                    _kill_process_tree(session.pid)

    def _stop_external_process(self, profile: ProfileConfig) -> None:
        proc = self._find_profile_process(profile)
        if proc is None:
            raise BrowserNotRunning(profile.id)
        try:
            browser = Chromium(f"127.0.0.1:{profile.port}")
            browser.quit(timeout=10, force=False)
        except Exception as exc:
            self._log.warning(f"关闭外部浏览器失败，终止进程: {exc}")
            _kill_process_tree(proc.pid)

    def force_kill(self, profile_id: str) -> ProfileRuntimeStatus:
        """强制终止该 Profile 的浏览器进程（任务超时/取消的兜底手段）。

        不走 Profile 专属线程：此时该线程通常正卡在浏览器调用里，
        直接结束进程树，让阻塞调用尽快抛错退出，之后可重新启动。

        只有确认进程退出才释放目录锁。杀不掉时 Profile 停在 STOPPING 隔离态，
        保留锁与 pid、禁止新任务，直到重试成功或进程自行退出。

        优先按会话记录的 pid 击杀（毫秒级）；只有拿不到 pid 或 pid 已失效时才回退到
        全进程扫描。全进程扫描在部分机器上需要数秒，期间可能有新任务启动，
        延迟的击杀会误杀新浏览器。
        """
        profile = self.get_profile(profile_id)
        self._invalidate_status(profile_id)
        with self._guard:
            session = self._sessions.get(profile_id)

        expected_pid = session.pid if session is not None else None
        had_session = session is not None

        # 1) 先标记 STOPPING 并保留会话与目录锁：此时新任务/新启动都不能把该 Profile 当成可用
        if session is not None:
            session.state = ProfileStatus.STOPPING
            session.last_error = "浏览器正在被强制终止"

        # 2) 终止进程树（按 pid 校验，毫秒级；只有完全没有会话时才回退到全量扫描）
        target_pid: int | None = None
        if expected_pid and self._is_profile_browser(expected_pid, profile):
            target_pid = expected_pid
        elif not had_session:
            proc = self._find_profile_process(profile)
            if proc is not None:
                target_pid = proc.pid

        killed: list[int] = []
        if target_pid is not None:
            _kill_process_tree(target_pid)
            killed.append(target_pid)

        # 3) 等待「实际被杀的进程」退出；没有 pid 说明本来就没有要等的进程
        gone = _wait_process_gone(target_pid)

        if session is not None:
            if not gone:
                # 杀不掉：保留会话、pid 与目录锁，Profile 停在 STOPPING 隔离态
                session.browser = None
                session.pid = target_pid
                session.state = ProfileStatus.STOPPING
                session.last_error = (
                    f"浏览器进程 {target_pid} 未在限定时间内退出，Profile 已隔离："
                    "不会启动新浏览器，也不会释放目录锁；请重试强制终止或手动结束该进程"
                )
                self._log.error(
                    f"强制终止 {profile_id} 未完成：进程 {target_pid} 仍在，Profile 进入隔离态"
                )
                return self._status_of(profile, session)

            session.browser = None
            session.pid = None
            session.state = ProfileStatus.ERROR
            session.last_error = "浏览器被强制终止"
            self._finalize_session(session)

        self._log.warning(f"强制终止 {profile_id}，结束进程: {killed}")
        return self.get_profile_status(profile_id)

    def _stopping_process_gone(self, session: _ProfileSession, profile: ProfileConfig) -> bool:
        """隔离态下确认进程是否真的消失：记录的 pid 和目录匹配进程都要查。"""
        if session.pid and not _wait_process_gone(session.pid, timeout=0.5):
            return False
        return self._find_profile_process(profile) is None

    @staticmethod
    def _is_profile_browser(pid: int, profile: ProfileConfig) -> bool:
        """确认 pid 确实是本 Profile 的 Chrome，避免误杀复用了 pid 的其他进程。"""
        try:
            cmdline = psutil.Process(pid).cmdline()
        except psutil.Error:
            return False
        target = os.path.normcase(os.path.abspath(profile.user_data_path))
        for arg in cmdline:
            if arg.startswith("--user-data-dir="):
                path = os.path.normcase(os.path.abspath(arg.split("=", 1)[1].strip('"')))
                return path == target
        return False

    # ---------------------------- 浏览器访问 ----------------------------
    def get_browser(self, profile_id: str) -> Chromium:
        """获取当前 Profile 的浏览器对象。

        只能在 Profile 专属线程（run_in_profile_thread）内调用，
        或在调用方自行保证串行访问的前提下使用。
        """
        session = self._sessions.get(profile_id)
        if session is None or session.state != ProfileStatus.RUNNING or not self._session_alive(session):
            self.start_profile(profile_id)
            session = self._sessions.get(profile_id)
        if session is None or session.browser is None:
            raise BrowserNotRunning(profile_id)
        return session.browser

    def open_url(self, profile_id: str, url: str, new_tab: bool = True) -> dict[str, str]:
        """在 Profile 专属线程里打开页面，返回 url / title。"""
        self.start_profile(profile_id)

        def _do() -> dict[str, str]:
            browser = self.get_browser(profile_id)
            if new_tab:
                tab = browser.new_tab(url)
            else:
                tab = browser.latest_tab
                tab.get(url)
            return {"url": tab.url, "title": tab.title}

        return self._run_in_session_thread(self._sessions[profile_id], _do, timeout=30)

    def run_in_profile_thread(
        self,
        profile_id: str,
        func: Callable[..., Any],
        *args: Any,
        timeout: float | None = None,
        **kwargs: Any,
    ) -> Any:
        """把任意浏览器操作投递到 Profile 专属线程执行。"""
        session = self._sessions.get(profile_id)
        if session is None:
            raise BrowserNotRunning(profile_id)
        return self._run_in_session_thread(session, func, *args, timeout=timeout, **kwargs)

    def execution_thread_id(self, profile_id: str) -> int | None:
        """Profile 专属线程的 ident；Workflow 实际就在这个线程里跑。"""
        session = self._sessions.get(profile_id)
        return session.thread_id if session is not None else None

    def execution_thread_alive(self, profile_id: str) -> bool:
        session = self._sessions.get(profile_id)
        return session is not None and session.pool.is_alive()

    def probe_session(self, profile_id: str, timeout: float = 3.0) -> bool:
        """在 Profile 线程里做一次轻量探活。

        用于异步终止卡死线程之后：线程能正常接活、浏览器仍响应才算健康；
        任一条不满足都返回 False，由调用方重启该 Profile 的浏览器。
        """
        session = self._sessions.get(profile_id)
        if session is None or not session.pool.is_alive() or session.browser is None:
            return False
        browser = session.browser
        try:
            future = session.pool.submit(lambda: bool(browser.states.is_alive))
            return bool(future.result(timeout=timeout))
        except BaseException:  # 含 ThreadKilled 注入：探活失败一律视为不健康，不能外抛
            return False

    @contextmanager
    def task_slot(
        self, profile_id: str, timeout: float | None = None, task_id: str | None = None
    ) -> Iterator[None]:
        """Profile 级任务独占：同一 Profile 同时只允许一个任务执行。"""
        session = self._sessions.get(profile_id)
        if session is None:
            raise BrowserNotRunning(profile_id)

        acquired = session.task_lock.acquire(timeout=timeout) if timeout is not None else session.task_lock.acquire()
        if not acquired:
            raise TaskLockTimeout(profile_id, timeout or 0)
        with self._guard:
            session.current_task_id = task_id
        try:
            yield
        finally:
            with self._guard:
                session.current_task_id = None
            session.task_lock.release()

    # ---------------------------- 配置构建 ----------------------------
    def build_options(self, profile: ProfileConfig) -> ChromiumOptions:
        options = ChromiumOptions()
        options.set_browser_path(find_chrome_executable(self.settings.browser.executable_path))
        options.set_local_port(profile.port)
        options.set_user_data_path(str(profile.user_data_path))
        options.set_argument("--no-first-run")
        options.set_argument("--no-default-browser-check")
        # 默认窗口 1920×1080（--window-size 是整窗外框尺寸，实测 1920×1080 时外框 1920×1080、
        # 页面内容区 1904×985；1080p 屏上会被任务栏挡住底部，所以按屏幕工作区收一下）
        # 想换尺寸可在 browser.extra_args 里再传 --window-size
        win_w, win_h = _window_size()
        options.set_argument(f"--window-size={win_w},{win_h}")
        # 不再传 --disable-blink-features=AutomationControlled：
        # 实测（Chrome 158 + CDP 连接）navigator.webdriver 本就为 false，该参数只换来
        # Chrome 顶部「不受支持的命令行标记」提示条。需要时可经 browser.extra_args 加回。
        #
        # DrissionPage 默认把通知权限写死成 2（阻止），新用户不可能出现该状态，属弱指纹；
        # 删掉这个键，恢复成 Chrome 默认的「询问」。
        options.remove_pref_from_file("profile.default_content_setting_values.notifications")
        for arg in self.settings.browser.extra_args:
            options.set_argument(arg)
        if self.settings.browser.headless:
            options.headless(True)
        return options

    # ---------------------------- 收尾 ----------------------------
    def shutdown(self, close_browsers: bool | None = None) -> None:
        """引擎退出清理。

        close_browsers=None 时遵循 browser.keep_alive：
        - keep_alive=True：保留浏览器进程（保留登录态与页面），仅释放锁和连接；
        - keep_alive=False：关闭所有由本引擎启动的浏览器。
        """
        close = (not self.settings.browser.keep_alive) if close_browsers is None else close_browsers
        for session in list(self._sessions.values()):
            profile_id = session.profile.id
            if close:
                try:
                    self.stop_profile(profile_id)
                except ProfileIsolated as exc:
                    # 进程未确认退出：目录锁必须保留，否则新实例会与存活进程抢同一 user_data_path
                    self._log.warning(f"退出时 {profile_id} 的浏览器进程未确认退出，保留目录锁: {exc}")
                except Exception as exc:
                    self._log.warning(f"退出时关闭 {profile_id} 失败: {exc}")
                    self._finalize_session(session)
            else:
                self._finalize_session(session, keep_browser=True)
        self.db.dispose()

    # ---------------------------- 内部实现 ----------------------------
    def _run_in_session_thread(
        self, session: _ProfileSession, func: Callable[..., Any], *args: Any, timeout: float | None = None
    ) -> Any:
        # 已在专属线程内（例如 Workflow 里再调 get_browser）直接执行，避免单线程池自锁
        if session.thread_id is not None and session.thread_id == threading.get_ident():
            return func(*args)
        try:
            future: Future = session.pool.submit(func, *args)
        except RuntimeError as exc:  # 线程池已退出（会话被并发销毁）
            raise BrowserNotRunning(session.profile.id) from exc
        try:
            return future.result(timeout=timeout)
        except FuturesTimeout as exc:
            # 会话被并发销毁时 future 可能永远不执行：调用方不能无限挂起
            raise BrowserNotRunning(session.profile.id) from exc

    def _get_or_create_session(self, profile: ProfileConfig) -> _ProfileSession:
        with self._guard:
            session = self._sessions.get(profile.id)
            if session is None:
                session = _ProfileSession(profile=profile)
                self._sessions[profile.id] = session
            return session

    def _status_of(self, profile: ProfileConfig, session: _ProfileSession) -> ProfileRuntimeStatus:
        return ProfileRuntimeStatus(
            profile_id=profile.id,
            name=profile.name,
            status=session.state,
            port=profile.port,
            user_data_path=profile.user_data_path,
            pid=session.pid,
            connected=session.state == ProfileStatus.RUNNING,
            current_task_id=session.current_task_id,
            last_error=session.last_error,
            debug_url=f"http://127.0.0.1:{profile.port}",
        )

    def _session_alive(self, session: _ProfileSession) -> bool:
        browser = session.browser
        if browser is None:
            return False
        try:
            if browser.states.is_alive:
                return True
        except Exception:
            pass
        # 连接对象失效时用调试端口做二次确认（例如 websocket 断开但进程仍在）
        return _debug_port_ready(session.profile.port)

    def _finalize_session(self, session: _ProfileSession, keep_browser: bool = False) -> None:
        with self._guard:
            if self._sessions.get(session.profile.id) is session:
                del self._sessions[session.profile.id]
        if not keep_browser:
            session.browser = None
            session.pid = None
        self._release_lock(session)
        try:
            session.pool.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass
        session.state = ProfileStatus.STOPPED if not keep_browser else session.state

    def _release_lock(self, session: _ProfileSession) -> None:
        lock = session.lock_handle
        session.lock_handle = None
        if lock is not None:
            try:
                lock.release()
            except Exception as exc:
                self._log.warning(f"释放 Profile 锁失败: {exc}")

    def _close_browser_quietly(self, session: _ProfileSession) -> None:
        browser = session.browser
        session.browser = None
        session.pid = None
        if browser is not None:
            try:
                browser.quit(timeout=5, force=True)
            except Exception:
                pass

    def _find_profile_process(self, profile: ProfileConfig) -> psutil.Process | None:
        """查找正在使用该 Profile 目录的 Chrome 主进程（经进程索引，短 TTL 缓存）。"""
        target = os.path.normcase(os.path.abspath(profile.user_data_path))
        return self._process_index().get(target)

    def _port_seems_open(self, port: int) -> bool:
        """端口是否有监听。快速路径走批量索引；索引不可用时回退逐个探测。"""
        ports = self._listening_ports()
        if ports is not None:
            return port in ports
        return _port_in_use(port)

    def _listening_ports(self) -> set[int] | None:
        """一次 net_connections 列出全部监听端口（短 TTL 缓存）；失败返回 None。

        逐个 connect 探测在部分环境会拖满超时（闭端口 ~150ms/个），
        列表批量读状态时这是主要耗时——批量索引一次 ~10ms 服务全部 Profile。
        """
        now = time.monotonic()
        cached = self._port_index_cache
        if cached is not None and (now - cached[0]) < PORT_INDEX_TTL:
            return cached[1]
        ports: set[int] | None
        try:
            ports = {
                conn.laddr.port
                for conn in psutil.net_connections(kind="tcp")
                if conn.status == psutil.CONN_LISTEN and conn.laddr
            }
        except (psutil.AccessDenied, psutil.Error, OSError):
            ports = None
        self._port_index_cache = (now, ports)
        return ports

    def _process_index(self) -> dict[str, psutil.Process]:
        """一次扫描建立 user_data_path -> Chrome 主进程 索引。

        列表/总览会对每个 Profile 查进程，逐个 process_iter 是 N×全量扫描；
        索引化后一次全量扫描服务所有 Profile，改短 TTL 换新鲜度。
        """
        now = time.monotonic()
        cached = self._process_index_cache
        if cached is not None and (now - cached[0]) < PROCESS_INDEX_TTL:
            return cached[1]
        index: dict[str, psutil.Process] = {}
        for proc in psutil.process_iter(["pid", "name", "cmdline"]):
            try:
                info = proc.info
                if (info.get("name") or "").lower() not in ("chrome.exe", "chrome"):
                    continue
                for arg in info.get("cmdline") or []:
                    if arg.startswith("--user-data-dir="):
                        data_dir = os.path.normcase(os.path.abspath(arg.split("=", 1)[1].strip('"')))
                        index.setdefault(data_dir, proc)
                        break
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue
        self._process_index_cache = (now, index)
        return index

    def _seed_profiles(self, seed_path: str | Path | None = None) -> None:
        # 默认读取「配置文件同目录」的 profiles.json；自定义配置目录不会误用项目默认种子
        if seed_path is not None:
            path = Path(seed_path)
        else:
            base = self.settings.config_path.parent if self.settings.config_path else CONFIG_DIR
            path = base / "profiles.json"
        if not path.is_file():
            return
        with self.db.session() as session:
            count = session.scalar(select(func.count()).select_from(ProfileRecord)) or 0
        if count:
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            self._log.warning(f"读取 Profile 种子文件失败: {path} ({exc})")
            return
        if not isinstance(data, list):
            self._log.warning(f"Profile 种子文件格式应为数组: {path}")
            return
        for item in data:
            try:
                self.create_profile(ProfileCreate(**item))
            except Exception as exc:
                self._log.warning(f"导入种子 Profile 失败: {item} ({exc})")


def _window_size() -> tuple[int, int]:
    """默认窗口 1920×1080；屏幕工作区（已扣任务栏）放不下时收到工作区大小。

    用 Windows 的 SPI_GETWORKAREA 取主屏工作区；非 Windows 或取不到就按 1920×1080。
    """
    width, height = 1920, 1080
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            rect = wintypes.RECT()
            # SPI_GETWORKAREA = 0x0030：主显示器去掉任务栏后的可用区域
            if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):
                width = min(width, int(rect.right - rect.left))
                height = min(height, int(rect.bottom - rect.top))
        except Exception:
            pass
    return max(800, width), max(600, height)


def _kill_process_tree(pid: int) -> None:
    try:
        proc = psutil.Process(pid)
        for child in proc.children(recursive=True):
            try:
                child.kill()
            except psutil.Error:
                pass
        proc.kill()
        try:
            proc.wait(timeout=5)
        except Exception:
            pass
    except Exception:
        pass


def _wait_process_gone(pid: int | None, timeout: float = 10.0) -> bool:
    """确认 pid 对应的进程已经退出（防止新 Chrome 与正在退出的旧进程抢同一 user_data_path）。"""
    if not pid:
        return True
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            proc = psutil.Process(pid)
            if not proc.is_running() or proc.status() == psutil.STATUS_ZOMBIE:
                return True
        except psutil.Error:
            return True
        time.sleep(0.1)
    return False
