"""桌面端请求、断线与窗口关闭。测试禁止读取真实手机。"""
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from desktop import App, run


class DesktopTests(unittest.TestCase):
    def setUp(self):
        fake = patch('desktop.mobile.adb',side_effect=AssertionError('测试禁止访问真实手机'))
        self.adb = fake.start()
        self.addCleanup(fake.stop)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.app = App(Path(folder.name))
        self.addCleanup(self.app.jobs.shutdown)

    def test_no_phone_call_on_start_and_query(self):
        rows=self.app.api("stations",{})["stations"]
        self.assertEqual(len(rows),2)
        self.assertEqual(self.app.api("ping",{})["state"],"idle")
        self.app.api("history",dict(id=rows[0]["id"]))
        self.adb.assert_not_called()

    def test_close_last_running_window(self):
        for handle in ['one','two']:
            self.app.api('ping',dict(window=handle))
        with patch.object(self.app.jobs,'status',return_value={'state':'running'}), \
                patch.object(self.app.jobs,'pause') as pause:
            self.app.api("leave",dict(window='one'))
            pause.assert_not_called()
            self.app.api("leave",dict(window='two'))
            pause.assert_not_called()
            self.assertFalse(self.app.finishing.is_set())

    def test_windowed_server_survives_long_gaps_until_quit(self):
        app = self.app
        with patch('desktop.LocalServer') as factory, patch('desktop.open_window'), \
                patch('desktop.App', return_value=app), patch.object(sys, 'argv', ['desktop.py']), \
                patch.object(app.jobs, 'status', return_value={'state':'running'}), \
                patch.object(app.jobs, 'pause') as pause, patch.object(app.jobs, 'shutdown') as shutdown, \
                patch('time.monotonic', return_value=time.monotonic()) as now:
            server = factory.return_value
            server.server_address = ('127.0.0.1', 18763)
            def handle():
                n = server.handle_request.call_count
                self.assertLessEqual(n, 4)
                if n == 1:
                    app.api('ping', {})
                elif n == 2:
                    app.api('leave', {})
                elif n == 3:
                    self.assertEqual(app.api('ping', {})['state'], 'running')
                else:
                    pause.assert_not_called()
                    shutdown.assert_not_called()
                    app.api('quit', {})
                    app.quit_replied.set()
                now.return_value += 3600
            server.handle_request.side_effect = handle
            run()
            self.assertEqual(server.handle_request.call_count, 4)
            pause.assert_called_once()
            shutdown.assert_called_once()

    def test_quit_finishes_current_station_before_shutdown(self):
        from test_collector import FakePhone, _page, FIRST, SECOND
        phone = FakePhone([_page([FIRST, SECOND], end=True)])
        jobs = self.app.jobs
        jobs.phone_factory = lambda: phone
        entered, release = threading.Event(), threading.Event()
        def visit(*args):
            entered.set()
            self.assertTrue(release.wait(5))
            return phone.visit(*args)
        with patch('collector.round_trip', side_effect=visit):
            jobs.start(2)
            try:
                self.assertTrue(entered.wait(3))
                self.assertEqual(self.app.api('leave', {})['state'], 'running')
                self.app.api('quit', {})
                info = self.app.api('ping', {})
                self.assertTrue(info['exiting'])
                self.assertEqual(info['state'], 'pausing')
                with self.assertRaisesRegex(ValueError, '正在退出'):
                    self.app.api('start', {})
            finally:
                release.set()
                jobs.wait_until_idle()
        self.assertEqual(phone.taps, [FIRST])
        self.assertEqual(jobs.status()['state'], 'paused')
        self.assertEqual(jobs.status()['done'], 1)
        self.assertEqual(len(self.app.api('stations', {})['stations']), 3)

    def test_invalid_data_and_busy_protection(self):
        with self.assertRaises(ValueError):
            self.app.api("favorite",dict(id=1,value='True'))
        with self.assertRaises(ValueError):
            self.app.api("start",dict(limit=-1))
        with patch.object(self.app.jobs,'status',return_value={'state':'pausing'}):
            for command in ('delete','import','start','resume'):
                with self.assertRaises(ValueError):
                    self.app.api(command,dict(id=1))
        self.assertEqual(len(self.app.api("stations",{})["stations"]),2)

    def test_new_phone_during_confirmation(self):
        with patch('desktop.detect',side_effect=[dict(model='A',serial='aa'),dict(model='B',serial='bb')]):
            self.assertEqual(self.app.api('detect',{}),dict(model='A'))
            with self.assertRaisesRegex(ValueError,'更换'):
                self.app.api('start',dict(limit=2))
        self.assertEqual(self.app.jobs.status()['state'],'idle')

    def test_disconnected_or_not_authorized(self):
        with patch('desktop.mobile.Path.is_file',return_value=True):
            self.adb.side_effect=['List of devices attached\n','List of devices attached\naaa unauthorized\n']
            for reason in ('没有连接','允许这台电脑'):
                with self.assertRaisesRegex(ValueError,reason):
                    self.app.api('detect',{})
