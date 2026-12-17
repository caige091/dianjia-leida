"""在电脑上模拟 UIAutomator 的失败与恢复，不接触真实手机。"""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch
from xml.etree import ElementTree as ET

from test_collector import ReplayPhone, SAMPLE
import amap_phone_test as app
from collector import Collector
import storage


def xml(nodes):
    root = ET.Element("hierarchy", rotation="0")
    children = {child for node in nodes for child in node}
    for node in nodes:
        node.set("package", app.APP)
        if node not in children:
            root.append(node)
    return ET.tostring(root, encoding="unicode") + "\nUI hierchary dumped to: /dev/tty"


class TreeReadTests(unittest.TestCase):
    def setUp(self):
        self.sim = ReplayPhone()
        self.listing, self.detail, self.rates = map(xml, self.sim.pages)
        self.dumps = Mock()
        self.commands = []
        self.focus = "mCurrentFocus=Window{1 " + app.APP + "/Main}"
        for mock in (patch.dict(os.environ, ANDROID_SERIAL="sim"),
                     patch("amap_phone_test.adb", side_effect=self.run_adb),
                     patch("collector.adb", side_effect=AssertionError("不应滑动")),
                     patch("amap_phone_test.TREE_RETRY_DELAYS", (0, 0)),
                     patch("amap_phone_test.time.sleep")):
            mock.start()
            self.addCleanup(mock.stop)

    def run_adb(self, *args):
        if args == ("devices",):
            return "List of devices attached\nsim device\n"
        self.assertEqual(args[:2], ("-s", "sim"))
        if args[2:] == app.TREE_DUMP:
            return self.dumps()
        if args[2:] == ("shell", "dumpsys", "window"):
            return self.focus
        if args[2:4] == ("shell", "input"):
            self.commands.append(args[4:])
            return ""
        if args[2:4] == ("shell", "date"):
            return SAMPLE["observedAt"]
        self.fail(str(args))

    def test_temporary_failures_retry_only_the_read(self):
        for failed in ("", "ERROR: could not get idle state.",
                       "ERROR: null root node returned by UiTestAutomationBridge.",
                       '<hierarchy rotation="0"><node', '<hierarchy><node></hierarchy>',
                       '<hierarchy rotation="0"></hierarchy>', subprocess.TimeoutExpired("adb", 18)):
            with self.subTest(failed=failed):
                self.dumps.reset_mock()
                self.dumps.side_effect = [failed, self.detail]
                self.assertIn(SAMPLE["name"], [app.label(n) for n in app.Phone().read()])
                self.assertEqual(self.dumps.call_count, 2)
                self.assertFalse(self.commands)

    def test_lost_focus_or_lock_does_not_retry(self):
        for focus in ("mCurrentFocus=Window{1 other/Main}", self.focus+" mDreamingLockscreen=true"):
            with self.subTest(focus=focus):
                self.focus = "mCurrentFocus=Window{1 " + app.APP + "/Main}"
                self.dumps.reset_mock()
                def change():
                    self.focus = focus
                    return ""
                self.dumps.side_effect = change
                with self.assertRaisesRegex(ValueError, "前台|解锁"):
                    app.Phone().read()
                self.assertEqual(self.dumps.call_count, 1)
                self.assertFalse(self.commands)

    def test_unrelated_windows_and_adb_errors_stop_immediately(self):
        for raw in (self.detail.replace(app.APP, "other"), self.detail.replace('rotation="0"', 'rotation="1"'),
                    ValueError("ADB 操作失败")):
            self.dumps.reset_mock()
            self.dumps.side_effect = [raw]
            with self.assertRaises(ValueError):
                app.Phone().read()
            self.assertEqual(self.dumps.call_count, 1)
            self.assertFalse(self.commands)

    def make_job(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        db = Path(folder.name) / "stations.sqlite3"
        storage.init_db(db)
        job = Collector(db)
        self.addCleanup(job.shutdown)
        return job

    def test_recovery_across_pages_never_repeats_input(self):
        job = self.make_job()
        self.dumps.side_effect = [self.listing, "", "<hierarchy>", self.detail,
                                  "", self.rates, self.rates, "", self.detail, "", self.listing]
        job.start(1)
        job._thread.join(5)
        state = job.status()
        self.assertEqual((state["state"], state["done"], state["failed"]), ("completed", 1, 0), state)
        self.assertEqual([c[0] for c in self.commands], ["tap", "tap", "keyevent", "keyevent"])
        self.assertEqual(len(storage.list_stations(job.path)), 1)
        self.assertEqual(sum("重读当前页面" in log["message"] for log in state["logs"]), 5)

    def test_persistent_failure_preserves_pending_station_and_resume(self):
        job = self.make_job()
        self.dumps.side_effect = [self.listing, "", "", "ERROR: null root node"]
        job.start(1)
        job._thread.join(5)
        state = job.status()
        self.assertEqual((state["state"], state["done"], state["failed"]), ("error", 0, 0), state)
        self.assertIn("连续 3 次", state["message"])
        self.assertIn("根节点", state["message"])
        self.assertEqual([c[0] for c in self.commands], ["tap"])
        self.assertFalse(storage.list_stations(job.path))
        self.dumps.side_effect = [self.listing, self.detail, self.rates, self.rates, self.detail, self.listing]
        job.resume()
        job._thread.join(5)
        self.assertEqual(job.status()["done"], 1, job.status())

    def test_lost_tree_during_entry_search_never_triggers_back(self):
        # 已进入本站，但价格模块尚未出现。补读失败时不能按旧页面操作。
        partial = xml(self.sim.pages[1][:-5])
        self.dumps.side_effect = [partial, "", "", ""]
        with self.assertRaisesRegex(app.TreeReadError, "连续 3 次"):
            app.round_trip(app.Phone(), self.sim.pages[0], SAMPLE["name"])
        self.assertEqual([c[0] for c in self.commands], ["tap"])


class DumpOutputTests(unittest.TestCase):
    def test_stderr_only_dump_failure_and_permission_error(self):
        with patch("amap_phone_test.subprocess.run") as run:
            for status in (0, 1):
                run.return_value = subprocess.CompletedProcess([], status, b"", b"ERROR: null root node")
                with self.assertRaisesRegex(app.TreeReadError, "根节点"):
                    app._tree_nodes(app.adb("-s", "sim", *app.TREE_DUMP))
            run.return_value = subprocess.CompletedProcess([], 1, b"", b"SecurityException")
            with self.assertRaises(ValueError):
                app.adb("-s", "sim", *app.TREE_DUMP)
