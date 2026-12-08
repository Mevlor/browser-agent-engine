"""统一异常定义。

所有模块抛出的业务异常都必须继承 BrowserAgentError，
方便 API / MCP / 调度层统一捕获并转换成任务失败结果。
"""

from __future__ import annotations

from typing import Any


class BrowserAgentError(Exception):
    """引擎内所有可预期异常的基类。"""


class ConfigError(BrowserAgentError):
    """配置文件缺失或字段非法。"""


class BrowserNotFound(BrowserAgentError):
    """找不到 Chrome 可执行文件。"""


class ProfileNotFound(BrowserAgentError):
    def __init__(self, profile_id: str):
        self.profile_id = profile_id
        super().__init__(f"Profile 不存在: {profile_id}")


class ProfileDisabled(BrowserAgentError):
    def __init__(self, profile_id: str):
        self.profile_id = profile_id
        super().__init__(f"Profile 已停用: {profile_id}")


class ProfileAlreadyExists(BrowserAgentError):
    def __init__(self, profile_id: str):
        self.profile_id = profile_id
        super().__init__(f"Profile 已存在: {profile_id}")


class ProfileConflict(BrowserAgentError):
    """Profile 状态冲突（如运行中改端口、端口已被其他 Profile 占用）。"""


class PortAlreadyInUse(BrowserAgentError):
    """端口被占用，且占用者不是本 Profile 的浏览器。"""

    def __init__(self, port: int, detail: str = ""):
        self.port = port
        msg = f"调试端口 {port} 已被占用，为避免接管错误浏览器，拒绝启动"
        super().__init__(f"{msg}。{detail}".strip())


class ProfileInUse(BrowserAgentError):
    """同一 Profile 目录已被另一个引擎实例锁定。"""

    def __init__(self, profile_id: str, detail: str = ""):
        self.profile_id = profile_id
        msg = f"Profile 目录已被其他引擎实例占用: {profile_id}"
        super().__init__(f"{msg}。{detail}".strip())


class WorkflowWriteDisabled(BrowserAgentError):
    """Workflow 写权限已关闭（workflow.write_enabled=false）。"""

    def __init__(self):
        super().__init__(
            "Workflow 写权限已关闭：在配置或设置接口中开启 workflow.write_enabled 后才能创建/修改"
        )


class WorkflowConflict(BrowserAgentError):
    """并发修改：磁盘内容与调用方读到的版本不一致。"""

    def __init__(self, workflow_id: str, current_digest: str):
        self.workflow_id = workflow_id
        self.current_digest = current_digest
        super().__init__(
            f"Workflow {workflow_id} 已被其他会话修改（当前指纹 {current_digest}），"
            "请重新读取最新源码后再修改"
        )


class WorkflowWriteError(BrowserAgentError):
    """Workflow 写入、校验或回滚失败。"""


class KnowledgeError(BrowserAgentError):
    """经验库读写失败（scope 非法、文件不可解析等）。"""


class CredentialError(BrowserAgentError):
    """凭据库读写失败（代号非法、导入解析失败、文件损坏等）。"""


class CredentialNotFound(BrowserAgentError):
    """凭据代号不存在。"""


class ScheduleNotFound(BrowserAgentError):
    """计划任务不存在。"""


class ScheduleInvalid(BrowserAgentError):
    """计划任务参数非法（频率、时间格式、Workflow/Profile 缺失等）。"""


class InspectError(BrowserAgentError):
    """页面结构检查失败（地址非法、打不开、脚本无返回）。"""


class ProfileIsolated(BrowserAgentError):
    """强制终止未能确认浏览器进程退出，Profile 处于隔离态。"""

    def __init__(self, profile_id: str, detail: str = ""):
        self.profile_id = profile_id
        msg = f"Profile 处于隔离状态（浏览器进程未确认退出），暂不可用: {profile_id}"
        super().__init__(f"{msg}。{detail}".strip())


class BrowserStartError(BrowserAgentError):
    def __init__(self, profile_id: str, port: int, detail: str = ""):
        self.profile_id = profile_id
        self.port = port
        super().__init__(f"Profile {profile_id} 浏览器启动失败（端口 {port}）: {detail}")


class BrowserNotRunning(BrowserAgentError):
    def __init__(self, profile_id: str):
        self.profile_id = profile_id
        super().__init__(f"Profile {profile_id} 的浏览器未运行")


class TaskLockTimeout(BrowserAgentError):
    def __init__(self, profile_id: str, timeout: float):
        self.profile_id = profile_id
        self.timeout = timeout
        super().__init__(f"等待 Profile {profile_id} 空闲超时（{timeout}s）")


class TaskCancelled(BrowserAgentError):
    def __init__(self, task_id: str = ""):
        self.task_id = task_id
        super().__init__(f"任务已取消: {task_id}".strip())


class WorkflowNotFound(BrowserAgentError):
    def __init__(self, workflow_id: str, version: str | None = None):
        self.workflow_id = workflow_id
        self.version = version
        suffix = f"@{version}" if version else ""
        super().__init__(f"Workflow 不存在或未通过校验: {workflow_id}{suffix}")


class WorkflowDisabled(BrowserAgentError):
    def __init__(self, workflow_id: str):
        self.workflow_id = workflow_id
        super().__init__(f"Workflow 已停用: {workflow_id}")


class WorkflowInvalid(BrowserAgentError):
    """manifest 或入口文件不符合规范。"""

    def __init__(self, workflow_id: str, reason: str):
        self.workflow_id = workflow_id
        self.reason = reason
        super().__init__(f"Workflow 定义非法: {workflow_id} - {reason}")


class WorkflowLoadError(BrowserAgentError):
    def __init__(self, workflow_id: str, reason: str):
        self.workflow_id = workflow_id
        super().__init__(f"Workflow 加载失败: {workflow_id} - {reason}")


class WorkflowImportError(BrowserAgentError):
    """Workflow 包（ZIP）导入失败。"""


class WorkflowExportError(BrowserAgentError):
    """Workflow 包导出失败。"""


class WorkflowParamError(BrowserAgentError):
    """任务参数不符合 manifest 定义。"""

    def __init__(self, workflow_id: str, errors: list[dict[str, Any]] | None = None, reason: str = ""):
        self.workflow_id = workflow_id
        self.errors = errors or []
        detail = reason or "; ".join(f"{e.get('field')}: {e.get('message')}" for e in self.errors)
        super().__init__(f"Workflow 参数校验失败: {workflow_id} - {detail}")


class TaskNotFound(BrowserAgentError):
    def __init__(self, task_id: str):
        self.task_id = task_id
        super().__init__(f"任务不存在: {task_id}")


class TaskStateError(BrowserAgentError):
    """非法的任务状态迁移或操作。"""

    def __init__(self, task_id: str, message: str):
        self.task_id = task_id
        super().__init__(f"任务 {task_id} 状态不允许该操作: {message}")


class EngineAlreadyRunning(BrowserAgentError):
    """同一数据库目录已有引擎实例在运行。"""

    def __init__(self, lock_path: str = ""):
        super().__init__(f"另一个引擎实例正在使用同一数据库{('：' + lock_path) if lock_path else ''}")


class SchedulerDegraded(BrowserAgentError):
    """存在过多无响应的执行线程，调度器拒绝新任务。"""

    def __init__(self, orphaned: int):
        super().__init__(
            f"调度器已降级：存在 {orphaned} 个无响应的执行线程，请重启服务后再提交任务"
        )


class SchedulerPaused(BrowserAgentError):
    """调度器已暂停：不再接受新任务，队列也不会出队。"""

    def __init__(self):
        super().__init__("调度器已暂停，暂不接受新任务；恢复后再提交")


class SchedulerNotRunning(BrowserAgentError):
    def __init__(self, message: str = "调度器未启动或正在停止"):
        super().__init__(message)


class WorkflowExecutionError(BrowserAgentError):
    """Workflow 执行失败，携带失败现场信息。"""

    def __init__(
        self,
        message: str,
        *,
        error_type: str = "WorkflowError",
        url: str | None = None,
        screenshot: str | None = None,
        traceback_text: str | None = None,
        details: dict[str, Any] | None = None,
    ):
        self.error_type = error_type
        self.url = url
        self.screenshot = screenshot
        self.traceback_text = traceback_text
        self.details = details or {}
        super().__init__(message)
