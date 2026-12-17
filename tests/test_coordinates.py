"""坐标服务回归。临时目录、内存 HTTP 请求和模拟的高德查询。"""
from contextlib import closing
import http.client
import io
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from desktop import App, CoordinateWindow, Handler, LOOPBACK


FIRST = "FakeA123" * 4
SECOND = "FakeB456" * 4
QUERY = dict(id=1, city="南通市")
EMPTY = dict(status="empty", candidates=[])


class CoordinateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.db = self.home / "stations.sqlite3"
        lookup = patch("amap_service.amap_lookup.lookup", return_value=EMPTY)
        self.lookup = lookup.start()
        self.addCleanup(lookup.stop)
        for name in ("desktop.mobile.adb", "collector.adb", "http.client.HTTPSConnection"):
            blocked = patch(name, side_effect=AssertionError("禁止访问手机或联网"))
            blocked.start()
            self.addCleanup(blocked.stop)
        # 此处隔离凭据存取，真实的 DPAPI 跨进程加解密由 test_amap_secret 覆盖。
        keys = {}
        store = patch("amap_service.amap_secret")
        self.store = store.start()
        self.addCleanup(store.stop)
        self.store.has_key.side_effect = keys.__contains__
        self.store.read_key.side_effect = keys.get
        self.store.save_key.side_effect = keys.__setitem__
        self.store.clear_key.side_effect = lambda home: keys.pop(home, None)

    def start_main(self):
        self.app = App(self.home)
        self.addCleanup(self.app.jobs.shutdown)

    def check_redaction(self, data):
        for value in (FIRST, SECOND):
            self.assertNotIn(value.lower().encode(), data.lower())

    def call(self, name, body=None, expected=200, **headers):
        # 仅替代 TCP 连接。由正式 Handler 解析 HTTP 请求、检查权限并构建响应。
        server = SimpleNamespace(host=LOOPBACK + ":18764", app=self.app)
        headers.setdefault("Host", server.host)
        if name.startswith("/"):
            request, data = "GET " + name, b""
        else:
            request, data = "POST /api/" + name, json.dumps(body or {}).encode()
            headers.setdefault("Origin", "http://" + server.host)
            headers.setdefault("X-Local-Key", self.app.token)
            headers["Content-Length"] = len(data)
        head = request + " HTTP/1.0\r\n" + "".join(f"{k}: {v}\r\n" for k, v in headers.items())
        raw = head.encode() + b"\r\n" + data
        out = io.BytesIO()
        sock = SimpleNamespace(makefile=lambda *_: io.BytesIO(raw), sendall=out.write)
        Handler(sock, (LOOPBACK, 1), server)
        reply = SimpleNamespace(makefile=lambda *_: io.BytesIO(out.getvalue()))
        with http.client.HTTPResponse(reply) as response:
            response.begin()
            payload = response.read()
            self.check_redaction(payload)
            self.check_redaction(str(response.headers).encode())
            self.assertEqual(response.status, expected)
            self.assertEqual(response.getheader("Cache-Control"), "no-store")
            if expected == 200 and name in ("backup", "export", "/", "/amap.html"):
                return payload
            return json.loads(payload)

    def test_standalone_does_not_create_or_migrate_station_database(self):
        self.app = CoordinateWindow(self.home)
        self.assertEqual(self.call("/health")["app"], "ChargeTime/coordinates")
        self.assertIn(self.app.token.encode(), self.call("/"))
        self.assertIn(b'type="password"', self.call("/"))
        self.assertEqual(self.call("amap-stations")["stations"], [])
        self.assertFalse(self.db.exists())
        with closing(sqlite3.connect(self.db)) as db:
            db.executescript("""
                CREATE TABLE stations(id, name, address, kind);
                INSERT INTO stations VALUES(1, '测试充电站', '崇川区测试路', '快充');
                CREATE TABLE job_runs(id, state, done);
                INSERT INTO job_runs VALUES(13, 'running', 22);
            """)
        before = self.db.read_bytes()
        # 重新创建独立窗口时同样不应触发采集任务恢复。
        self.app = CoordinateWindow(self.home)
        row, = self.call("amap-stations")["stations"]
        self.assertEqual(row, dict(id=1, name="测试充电站", address="崇川区测试路", type="快充"))
        result = self.call("amap-query", dict(QUERY, key=FIRST))
        self.assertTrue(result["configured"] and result["standalone"])
        self.lookup.assert_called_once_with(FIRST, row, QUERY["city"])
        for name in ("delete", "start", "quit", "backup"):
            self.call(name, {"id": 1}, 400)
        self.assertFalse(self.app.quit_replied.is_set())
        self.call("amap-close")
        self.assertTrue(self.app.quit_replied.is_set())
        self.assertEqual(self.db.read_bytes(), before)

    def test_authentication_and_length_limits_block_mutations(self):
        self.start_main()
        req = dict(QUERY, key=FIRST)
        for headers in ({"Host": "invalid.local"}, {"Origin": "http://invalid.local"},
                        {"X-Local-Key": ""}, {"X-Local-Key": "other-window"}):
            self.call("amap-query", req, 403, **headers)
        self.call("amap-query", dict(req, extra="x" * 2048), 400)
        for invalid in ({"id": True}, {"id": 0}, {"id": 2**63}, {"id": 100},
                        {"city": "南通&"}, {"key": ""}, {"key": None}):
            self.call("amap-query", dict(req, **invalid), 400)
        self.call("amap-query", QUERY, 400)
        self.assertEqual(self.call("amap-status")["attempts"], 0)
        self.assertFalse(self.call("amap-status")["configured"])
        self.app.finishing.set()
        self.call("amap-query", req, 400)
        self.lookup.assert_not_called()

    def test_verified_key_shared_across_windows_and_clear(self):
        self.start_main()
        station = self.call("amap-stations")["stations"][0]
        self.assertEqual(set(station), {"id", "name", "address", "type"})
        self.assertFalse(self.call("amap-status")["standalone"])
        result = self.call("amap-query", dict(QUERY, key=" " + FIRST + " "))
        self.assertTrue(result["configured"])
        self.assertEqual(result["status"], "empty")
        self.assertEqual((result["attempts"], result["successes"]), (1, 1))
        self.lookup.assert_called_once_with(FIRST, station, QUERY["city"])
        self.assertIn(self.app.token.encode(), self.call("/amap.html"))
        self.call("backup")
        self.call("export")
        self.call("stations")
        self.call("ping")
        for f in self.home.iterdir():
            if f.is_file():
                self.check_redaction(f.read_bytes())
        standalone = CoordinateWindow(self.home)
        self.assertTrue(standalone.api("amap-status", {})["configured"])
        point = dict(name=station["name"], longitude=120.9, latitude=31.9)
        self.lookup.return_value = dict(status="matched", candidates=[point])
        response = standalone.api("amap-query", QUERY.copy())
        self.assertEqual(response["candidates"], [point])
        self.lookup.assert_called_with(FIRST, station, QUERY["city"])
        self.call("amap-clear", expected=403, Origin="http://invalid.local")
        self.assertTrue(self.call("amap-status")["configured"])
        self.assertFalse(self.call("amap-clear")["configured"])
        with self.assertRaises(ValueError):
            standalone.api("amap-query", QUERY.copy())
        self.assertEqual(self.lookup.call_count, 2)

    def test_failed_verification_keeps_previous_key_and_redacts_errors(self):
        self.start_main()
        with patch("amap_service.time") as clock:
            clock.monotonic.return_value = 100.0
            self.call("amap-query", dict(QUERY, key=FIRST))
            for err in (ValueError("rejected " + SECOND.lower()),
                        RuntimeError("bad URL?key=" + SECOND)):
                self.lookup.side_effect = err
                self.call("amap-query", dict(QUERY, key=SECOND), 400)
            status = self.call("amap-status")
            self.assertEqual((status["attempts"], status["successes"]), (3, 1))
            self.lookup.side_effect = None
            with patch.object(self.store, "save_key", side_effect=ValueError("无法保存高德 Key")):
                self.call("amap-query", dict(QUERY, key=SECOND), 400)
            self.call("amap-query", QUERY)
            self.assertEqual(self.lookup.call_args.args[0], FIRST)
            self.assertEqual(self.lookup.call_count, 5)
            self.assertEqual(clock.sleep.call_count, 4)
            self.assertAlmostEqual(clock.sleep.call_args.args[0], .6)
        with patch.object(self.app.coordinates, "api", side_effect=OSError(SECOND)):
            self.call("amap-query", dict(QUERY, key=SECOND), 500)
        for log in self.home.glob("*.log"):
            self.check_redaction(log.read_bytes())

    def test_concurrent_mutations_are_rejected_but_status_is_available(self):
        self.start_main()
        with self.app.coordinates.lock:
            self.call("amap-clear", expected=400)
            self.call("amap-query", dict(QUERY, key=FIRST), 400)
            self.assertEqual(self.call("amap-status")["attempts"], 0)
        self.lookup.assert_not_called()
