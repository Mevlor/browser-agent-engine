"""测试辅助函数。"""

from __future__ import annotations

from typing import Any


def make_profile(pm, profile_id: str = "account_a", port: int = 9501, **kwargs: Any):
    payload: dict[str, Any] = {
        "id": profile_id,
        "name": kwargs.pop("name", profile_id),
        "port": port,
        "enabled": kwargs.pop("enabled", True),
    }
    payload.update(kwargs)
    return pm.create_profile(payload)
