# -*- coding: utf-8 -*-
"""F05+F06 窄测试：失败必须被看见。

F05：`apply_key_settings` 的保存结果必须上抛，界面不得在保存失败时提示“已保存”。
F06：`_dispatch_post` 的失败列表必须被统一消费（累计计数 + 节流日志）。
全部使用假对象，不创建 Tk 窗口、不触发真实注入。
"""
import threading

from keysync.engine import SyncEngine
from keysync.ui.dialogs import KeySettingsDialog


class FakeEngine:
    enabled = False

    def __init__(self):
        self.cancel_count = 0

    def cancel_hotkey_capture(self):
        self.cancel_count += 1


class FakeApp:
    def __init__(self, ok, err):
        self.engine = FakeEngine()
        self.result = (ok, err)
        self.settings_key_dialog = None
        self.applied = None

    def apply_key_settings(self, cfg):
        self.applied = cfg
        return self.result

    def _close_settings(self):
        self.settings_key_dialog = None


class FakeSaveDialog:
    """复用 KeySettingsDialog 的真实 _save 逻辑，其余用假对象。"""

    _save = KeySettingsDialog._save
    _stop_recording = KeySettingsDialog._stop_recording

    def __init__(self, ok, err):
        self.app = FakeApp(ok, err)
        self.engine = self.app.engine
        self.recording_target = None
        self.status = []
        self.draft = {
            "toggle": [0, 0x77], "follow": [0, 0], "park": [0, 0x47],
            "macro": [0, 0x7B], "teleport_toggle": [2, 0x47], "teleport": [2, 0x5A],
            "leave_menu": [0, 0x55],
            "wl": [], "move": [], "ground": [],
        }

    def _sync_ground_draft_from_vars(self):
        return None

    def _set_status(self, text, color=None):
        self.status.append(text)


# ---------- F05：保存失败不得报成功 ----------

def test_save_failure_shows_error_not_success():
    dlg = FakeSaveDialog(ok=False,
                         err="PermissionError: [Errno 13] Permission denied: 'keysync_config.json.tmp'")
    dlg._save()
    assert dlg.status and "保存失败" in dlg.status[-1]
    # 界面只显示归因短句，不暴露异常原文与临时文件路径
    assert "拒绝访问" in dlg.status[-1]
    assert "PermissionError" not in dlg.status[-1]
    assert ".tmp" not in dlg.status[-1]
    assert not any("已保存并应用" in s for s in dlg.status)


def test_save_success_reports_saved():
    dlg = FakeSaveDialog(ok=True, err=None)
    dlg._save()
    assert dlg.status[-1] == "键位已保存并应用"


def test_save_passes_all_draft_fields_upstream():
    dlg = FakeSaveDialog(ok=True, err=None)
    dlg._save()
    assert dlg.app.applied["hotkey_vk"] == 0x77
    assert "ground_macros" in dlg.app.applied


# ---------- F06：发送失败必须被消费 ----------

class FakeEngineObj:
    _report_post_failures = SyncEngine._report_post_failures

    def __init__(self):
        self.lock = threading.Lock()
        self._post_fail_count = 0
        self._post_fail_last = {}
        self.logs = []

    def log(self, msg):
        self.logs.append(msg)


def test_post_failures_are_counted_and_logged_once():
    eng = FakeEngineObj()
    eng._report_post_failures([100, 200], "按键转发")
    eng._report_post_failures([300], "按键转发")  # 节流窗口内，不再记录
    assert eng._post_fail_count == 3
    assert len(eng.logs) == 1
    assert "按键转发" in eng.logs[0] and "累计 2 次" in eng.logs[0]


def test_post_failures_distinct_contexts_logged_separately():
    eng = FakeEngineObj()
    eng._report_post_failures([100], "按键转发")
    eng._report_post_failures([100], "释放残留按键")
    assert len(eng.logs) == 2


def test_no_failure_means_no_log():
    eng = FakeEngineObj()
    eng._report_post_failures([], "按键转发")
    assert eng._post_fail_count == 0
    assert eng.logs == []

