"""启动参数回归：不再带 AutomationControlled 提示条参数，且删掉写死的通知权限。"""

from __future__ import annotations

from app.managers.profile_manager import _window_size
from helpers import make_profile


def test_options_omit_automation_flag_and_notification_pref(pm) -> None:
    make_profile(pm, "opts_probe", 29701)
    options = pm.build_options(pm.get_profile("opts_probe"))

    assert "--disable-blink-features=AutomationControlled" not in options.arguments
    win_w, win_h = _window_size()
    assert f"--window-size={win_w},{win_h}" in options.arguments
    assert win_w <= 1920 and win_h <= 1080  # 1080p 屏会按工作区扣掉任务栏
    # DrissionPage 默认把 notifications 写成 2（阻止），必须从 Preferences 里删掉
    assert "profile.default_content_setting_values.notifications" in options._prefs_to_del
