"""项目路径工具：目录定位、路径解析、Chrome 可执行文件查找。"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

from .errors import BrowserNotFound

# backend/app/utils/paths.py -> backend/app/utils -> backend/app -> backend -> 项目根
PROJECT_ROOT = Path(__file__).resolve().parents[3]
CONFIG_DIR = PROJECT_ROOT / "config"

_WINDOWS_CHROME_CANDIDATES = (
    r"{PROGRAMFILES}\Google\Chrome\Application\chrome.exe",
    r"{PROGRAMFILES(X86)}\Google\Chrome\Application\chrome.exe",
    r"{LOCALAPPDATA}\Google\Chrome\Application\chrome.exe",
)


def ensure_dir(path: str | Path) -> Path:
    """确保目录存在并返回 Path。"""
    p = Path(path)
    p.mkdir(parents=True, exist_ok=True)
    return p


def resolve_path(value: str | Path, base: Path = PROJECT_ROOT) -> Path:
    """相对路径按项目根目录解析，绝对路径原样返回。"""
    p = Path(value).expanduser()
    return p if p.is_absolute() else (base / p).resolve()


def find_chrome_executable(configured: str = "") -> str:
    """按 配置 -> 环境变量 -> 系统默认安装位置 -> PATH 的顺序查找 Chrome。"""
    if configured:
        p = Path(configured).expanduser()
        if p.is_file():
            return str(p)
        raise BrowserNotFound(f"配置的 Chrome 路径不存在: {configured}")

    env_path = os.environ.get("CHROME_PATH", "").strip()
    if env_path and Path(env_path).is_file():
        return env_path

    for template in _WINDOWS_CHROME_CANDIDATES:
        raw = template.format(
            **{
                "PROGRAMFILES": os.environ.get("PROGRAMFILES", r"C:\Program Files"),
                "PROGRAMFILES(X86)": os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"),
                "LOCALAPPDATA": os.environ.get("LOCALAPPDATA", ""),
            }
        )
        if raw and Path(raw).is_file():
            return raw

    for name in ("chrome", "google-chrome", "chromium"):
        found = shutil.which(name)
        if found:
            return found

    raise BrowserNotFound(
        "未找到 Chrome。请在 config/settings.json 的 browser.executable_path 中指定 chrome.exe 路径"
    )


#: Windows 不允许作为文件名的设备名（不区分大小写，带扩展名同样无效）
_WINDOWS_RESERVED = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{index}" for index in range(1, 10)),
    *(f"LPT{index}" for index in range(1, 10)),
}


#: Windows 文件名中不允许出现的字符（`\` 与 `/` 另行判断）
_INVALID_NAME_CHARS = set('<>:"|?*')


def is_plain_filename(value: object) -> bool:
    """只接受单层文件名：非空、无路径分隔符、不是 . / .. .

    同时拒绝 Windows 保留设备名、非法字符与首尾空格/结尾点：这些名字在 Windows 上
    要么无法创建，要么会被系统截断，落到 URL 里会指向另一个路径。
    """
    if not isinstance(value, str):
        return False
    name = value
    if not name or name in (".", ".."):
        return False
    if name != name.strip():
        return False
    if "/" in name or "\\" in name:
        return False
    if any(char in _INVALID_NAME_CHARS for char in name):
        return False
    if name != name.rstrip(" ."):
        return False
    if name.split(".")[0].upper() in _WINDOWS_RESERVED:
        return False
    return Path(name).name == name


def is_within(path: str | Path, base: str | Path) -> bool:
    """判断 path 是否位于 base 目录内（防路径穿越）。"""
    try:
        Path(path).resolve().relative_to(Path(base).resolve())
        return True
    except ValueError:
        return False


def redact_paths(text: str) -> str:
    """把项目根目录与用户目录替换成占位符，避免对外返回本机绝对路径。"""
    if not text:
        return text
    candidates = [(str(PROJECT_ROOT), "<project>"), (str(Path.home()), "~")]
    result = text
    for raw, placeholder in candidates:
        if not raw:
            continue
        for variant in {raw, raw.replace("\\", "\\\\")}:
            result = result.replace(variant + os.sep, placeholder + "/")
            result = result.replace(variant + "/", placeholder + "/")
            result = result.replace(variant, placeholder)
    return result
