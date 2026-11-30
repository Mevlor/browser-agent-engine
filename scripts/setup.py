"""一键安装脚本：建 venv、装 Python 依赖、构建前端。

在仓库根目录执行：
    python scripts/setup.py                  # 全量安装
    python scripts/setup.py --skip-frontend  # 只装 Python 依赖

双击仓库根目录的 setup.bat 等价于第一种。只用标准库——运行本脚本时
虚拟环境里还没有任何第三方包。
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VENV = ROOT / ".venv"
PY_MIN = (3, 11)


def venv_python() -> Path:
    if os.name == "nt":
        return VENV / "Scripts" / "python.exe"
    return VENV / "bin" / "python"


def run(cmd: list, *, cwd: Path = ROOT) -> None:
    printable = " ".join(str(c) for c in cmd)
    print(f"  $ {printable}")
    # PYTHONUTF8=1：避免旧 pip 在中文 Windows 上按 GBK 读 requirements 崩溃
    env = {**os.environ, "PYTHONUTF8": "1"}
    proc = subprocess.run([str(c) for c in cmd], cwd=str(cwd), env=env)
    if proc.returncode != 0:
        sys.exit(f"[失败] 命令退出码 {proc.returncode}: {printable}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Browser Agent Engine 一键安装")
    parser.add_argument("--skip-frontend", action="store_true", help="跳过前端构建，只装 Python 依赖")
    args = parser.parse_args()

    print("== Browser Agent Engine 安装 ==")
    print(f"目录: {ROOT}")
    if sys.version_info < PY_MIN:
        sys.exit(f"[失败] 需要 Python {PY_MIN[0]}.{PY_MIN[1]}+，当前是 {sys.version.split()[0]}")

    # 1) 虚拟环境
    print("\n[1/3] 虚拟环境")
    if venv_python().is_file():
        print("  .venv 已存在，跳过创建")
    else:
        run([sys.executable, "-m", "venv", str(VENV)])

    # 2) Python 依赖。先升级 pip：旧 pip（24.x）在中文 Windows 上会按 GBK
    #    解码 requirements.txt，遇到中文注释直接崩（UnicodeDecodeError）。
    print("\n[2/3] Python 依赖")
    run([venv_python(), "-m", "pip", "install", "--upgrade", "pip", "--disable-pip-version-check"])
    run([venv_python(), "-m", "pip", "install", "-r", str(ROOT / "backend" / "requirements.txt"), "--disable-pip-version-check"])

    # 3) 前端构建
    print("\n[3/3] 前端管理后台")
    if args.skip_frontend:
        print("  已跳过（--skip-frontend）")
    else:
        npm = shutil.which("npm")
        if npm is None:
            print("  [跳过] 未找到 Node.js / npm，前端暂不构建。")
            print("         安装 Node.js（LTS）后重新运行本脚本即可补上；")
            print("         或手动执行：cd frontend && npm install && npm run build")
        else:
            run([npm, "install"], cwd=ROOT / "frontend")
            run([npm, "run", "build"], cwd=ROOT / "frontend")

    print("\n== 安装完成 ==")
    if args.skip_frontend or shutil.which("npm") is None:
        print("注意：前端尚未构建，管理后台暂时打不开（服务本身可用）。")
    print("启动方式（任选其一）：")
    if os.name == "nt":
        print("  1. 双击 Start-Engine.bat（托盘常驻）")
        print("  2. 命令行：.venv\\Scripts\\python.exe scripts\\server.py")
    else:
        print("  命令行：.venv/bin/python scripts/server.py")
    print("管理后台: http://127.0.0.1:9000/")


if __name__ == "__main__":
    main()
