"""文件访问签名。

`/files/*` 由 StaticFiles 直接提供，浏览器加载图片、点击下载都无法附加自定义 header，
所以开启鉴权后改用短期签名链接：`?exp=<时间戳>&sig=<HMAC>`。
签名密钥复用 `server.auth_token`，令牌为空时不启用签名（仅本机访问）。
"""

from __future__ import annotations

import hashlib
import hmac
import time

#: 默认有效期（秒）
DEFAULT_TTL = 600


def _digest(path: str, exp: int, key: str) -> str:
    message = f"{path}:{exp}".encode("utf-8")
    return hmac.new(key.encode("utf-8"), message, hashlib.sha256).hexdigest()[:32]


def sign_path(path: str, key: str, ttl: int = DEFAULT_TTL) -> str:
    """给路径追加 exp/sig 查询参数并返回。"""
    if not key:
        return path
    exp = int(time.time()) + max(30, int(ttl))
    signature = _digest(path, exp, key)
    separator = "&" if "?" in path else "?"
    return f"{path}{separator}exp={exp}&sig={signature}"


def verify_path(path: str, key: str, exp: str | int | None, sig: str | None) -> bool:
    """校验签名与有效期。exp/sig 缺失或过期都返回 False。"""
    if not key or not exp or not sig:
        return False
    try:
        exp_int = int(exp)
    except (TypeError, ValueError):
        return False
    if exp_int < int(time.time()):
        return False
    return hmac.compare_digest(_digest(path, exp_int, key), str(sig))
