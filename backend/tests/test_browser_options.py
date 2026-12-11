"""启动参数回归：不再带 AutomationControlled 提示条参数，且删掉写死的通知权限。"""

from __future__ import annotations

from helpers import make_profile


def test_options_omit_automation_flag_and_notification_pref(pm) -> None:
    make_profile(pm, "opts_probe", 29701)
    options = pm.build_options(pm.get_profile("opts_probe"))

    assert "--disable-blink-features=AutomationControlled" not in options.arguments
    # DrissionPage 默认把 notifications 写成 2（阻止），必须从 Preferences 里删掉
    assert "profile.default_content_setting_values.notifications" in options._prefs_to_del
