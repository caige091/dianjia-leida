"""服务仅监听回环地址。仅在用户主动查坐标时连接高德 Web 服务。"""
import argparse
from contextlib import suppress
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys
import threading
import time
import traceback
import webbrowser

import amap_phone_test as mobile
from amap_service import Coordinates, CoordinateWindow
from collector import Collector
import storage


ROOT = Path(__file__).resolve().parent
HOME = Path(os.environ.get('LOCALAPPDATA') or Path.home()) / "ChargeTime"
UI = ROOT / 'ui'
LOOPBACK = "127.0.0.1"
MIME = {"index.html":"text/html", "app.css":"text/css", "app.js":"text/javascript", "mark.svg":"image/svg+xml"}
MIME.update({"amap.html":"text/html", "amap.js":"text/javascript", "amap.css":"text/css"})
MAX_BODY = 32 * 1024 * 1024


def check(ok, message):
    if not ok:
        raise ValueError(message)


def detect():
    if not Path(mobile.ADB).is_file():
        raise ValueError("未找到 adb.exe，请设置 ANDROID_HOME 指向 Android SDK，再启动程序。")
    lines = [line.split() for line in mobile.adb("devices", "-l").splitlines()[1:] if line.strip()]
    check(lines, "没有连接手机。请用数据线连接手机并开启 USB 调试。")
    check(len(lines) == 1, "检测到多台设备。请只保留要采集的手机。")
    device = lines[0]
    check(device[1] != "unauthorized", "请解锁手机，确认允许这台电脑进行 USB 调试。")
    check(device[1] == "device", "设备离线，请重新连接数据线。")
    model = next((s[6:] for s in device if s.startswith("model:")), "安卓手机")
    return {"model": model, "serial": device[0]}


def number(value):
    check(type(value) is int and value > 0, "站点编号无效。")
    return value


class App:
    def __init__(self, home, seed=True):
        home.mkdir(parents=True, exist_ok=True)
        self.home, self.db = home, home / 'stations.sqlite3'
        storage.init_db(self.db, ROOT / 'samples/amap-phone-2026-12-15.json' if seed else None)
        self.token = secrets.token_urlsafe(32)
        self.coordinates = Coordinates(home)
        self.jobs = Collector(self.db)
        self.lock = threading.RLock()
        self.finishing = threading.Event()
        self.quit_replied = threading.Event()
        self.serial = None

    def api(self, name, obj):
        if name.startswith('amap-'):
            check(not self.finishing.is_set(), "正在退出，请重新打开。")
            return self.coordinates.api(name, obj)
        if name in ('ping', 'leave'):
            # 兼容旧窗口的 leave。界面刷新、休眠和关闭均不改变任务状态。
            return dict(self.jobs.status(), exiting=self.finishing.is_set())
        if name == "stations":
            return {"stations":storage.list_stations(self.db), "path":str(self.db)}
        if name == 'history':
            return storage.history(self.db, number(obj.get("id")))
        if name == "export":
            return storage.export_csv(self.db)
        if name == "backup":
            return json.dumps(storage.backup_data(self.db), ensure_ascii=False, indent=2).encode("utf8")
        with self.lock:
            check(not self.finishing.is_set(), "正在退出，请重新打开。")
            busy = self.jobs.status()['state'] in ('running','pausing','stopping')
            if name == "favorite":
                check(type(obj.get('value')) is bool, "收藏标记无效。")
                storage.set_favorite(self.db, number(obj.get('id')), obj['value'])
            elif name in ('delete', 'import'):
                check(not busy, "请先暂停采集，等当前站点保存后再管理数据。")
                if name == "delete":
                    storage.delete_station(self.db, number(obj.get('id')))
                else:
                    return {"added":storage.import_data(self.db, obj)}
            elif name == "detect":
                device = detect()
                self.serial = device['serial']
                return {"model":device['model']}
            elif name in ('start','resume'):
                check(not busy, "已有采集正在运行。")
                limit = obj.get('limit', 0)
                check(type(limit) is int and 0 <= limit <= 9999, "采集数量应为 1 至 9999，或选全部。")
                device = detect()
                check(self.serial in (None, device['serial']), "设备已更换，请重新检测并确认手机。")
                self.serial = device['serial']
                # 仅在程序进程内固定设备，Phone 会核对序列号后再操作。
                os.environ['ANDROID_SERIAL'] = self.serial
                if name == 'start':
                    self.jobs.start(limit, refresh=obj.get("refresh", False))
                else:
                    self.jobs.resume()
                return self.jobs.status()
            elif name in ('pause','stop'):
                getattr(self.jobs, name)()
                return self.jobs.status()
            elif name == "quit":
                # 允许当前站完成、保存和返回列表，禁止其他窗口启动下一任务。
                with self.jobs.lock:
                    if self.jobs.status()['state'] == 'running':
                        self.jobs.pause()
                    self.finishing.set()
            else:
                raise ValueError("未知操作。")
            return {"ok":True}


class LocalServer(ThreadingHTTPServer):
    allow_reuse_address = False
    daemon_threads = True


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, code, content, mime="application/json", filename=None):
        if isinstance(content, (dict, list)):
            content = json.dumps(content, ensure_ascii=False, allow_nan=False)
        if isinstance(content, str):
            content = content.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", mime+"; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; style-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'none'; form-action 'none'")
        if filename:
            self.send_header("Content-Disposition", 'attachment; filename="'+filename+'"')
        self.end_headers()
        with suppress(ConnectionError):
            self.wfile.write(content)

    def do_GET(self):
        if self.headers.get("Host") != self.server.host:
            return self.reply(403,{})
        standalone = isinstance(self.server.app, CoordinateWindow)
        if self.path == '/health':
            return self.reply(200, {"app":"ChargeTime/coordinates" if standalone else "ChargeTime/local-v1", "version":5})
        path = 'index.html' if self.path == '/' else self.path[1:]
        if standalone and path == 'index.html':
            path = 'amap.html'
        if path not in MIME:
            return self.reply(404,{})
        content = (UI/path).read_bytes()
        if path.endswith(".html"):
            content = content.replace(b"__APP_TOKEN__",self.server.app.token.encode('ascii'))
        self.reply(200, content, MIME[path])

    def do_POST(self):
        app = self.server.app
        if (self.headers.get("Host") != self.server.host or
            self.headers.get("Origin") != 'http://'+self.server.host or
            not secrets.compare_digest(self.headers.get("X-Local-Key",'').encode(), app.token.encode())):
            return self.reply(403,{"error":"窗口已过期，请重新打开程序。"})
        try:
            check(self.path.startswith('/api/'), "未知命令。")
            name = self.path[5:]
            size = int(self.headers.get('Content-Length', '0'))
            check(0 < size <= MAX_BODY, "数据不得超过 32 MB。")
            if name.startswith('amap-'):
                check(size <= 2048, "坐标请求过长。")
            obj = json.loads(self.rfile.read(size).decode("utf-8-sig"))
            check(isinstance(obj,dict), "请选择本程序导出的 JSON 备份。")
            result = app.api(name,obj)
            if name == 'quit':
                try:
                    app.jobs.wait_until_idle()
                    return self.reply(200,result)
                finally:
                    app.quit_replied.set()
            if name in ("backup","export"):
                ext = 'json' if name == 'backup' else 'csv'
                return self.reply(200,result,'application/json' if ext=='json' else 'text/csv','electricity-price-radar.'+ext)
            self.reply(200,result)
        except (ValueError, RuntimeError, TimeoutError, subprocess.SubprocessError, FileNotFoundError) as exc:
            self.reply(400,{"error":str(exc) or "操作失败，请检查手机连接。"})
        except sqlite3.Error:
            self.reply(409,{"error":"数据库操作未完成，请检查磁盘空间和备份内容。"})
        except Exception:
            if self.path.startswith('/api/amap-'):
                return self.reply(500,{"error":"本机坐标服务未完成操作，请检查配置。"})
            with (app.home/'error.log').open('a',encoding='utf-8') as out:
                traceback.print_exc(file=out)
            self.reply(500,{"error":"操作未完成，请查看数据目录中的 error.log。" })


def open_window(url):
    for folder, relative in [('ProgramFiles(x86)','Microsoft/Edge/Application/msedge.exe'),
                             ('ProgramFiles','Microsoft/Edge/Application/msedge.exe'),
                             ('ProgramFiles','Google/Chrome/Application/chrome.exe')]:
        root = os.getenv(folder)
        if root and (Path(root)/relative).is_file():
            subprocess.Popen([str(Path(root)/relative),'--app='+url,'--window-size=1320,890'])
            return
    webbrowser.open(url)


def run_coordinates(home, port, no_window):
    url = f'http://{LOOPBACK}:{port}/'
    try:
        server = LocalServer((LOOPBACK, port), Handler)
    except OSError:
        if no_window:
            raise
        with suppress(OSError, ValueError, http.client.HTTPException):
            client = http.client.HTTPConnection(LOOPBACK, port, timeout=2)
            client.request('GET', '/health')
            if json.loads(client.getresponse().read(200)).get('app') == 'ChargeTime/coordinates':
                open_window(url)
                return
        raise RuntimeError("坐标工具端口被占用。")
    with server:
        server.host = "%s:%s" % server.server_address
        server.app = app = CoordinateWindow(home)
        server.timeout = .5
        if not no_window:
            open_window('http://' + server.host + '/')
        while not app.quit_replied.is_set() and time.monotonic() - app.coordinates.activity < 1800:
            server.handle_request()


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=HOME)
    parser.add_argument("--port", type=int, default=18763)
    parser.add_argument("--no-window",action="store_true")
    parser.add_argument("--empty",action="store_true")
    parser.add_argument("--coordinates", action="store_true", help="只读打开高德坐标工具")
    args = parser.parse_args()
    if args.coordinates:
        return run_coordinates(args.data_dir, 18764 if args.port == 18763 else args.port, args.no_window)
    try:
        server = LocalServer((LOOPBACK,args.port), Handler)
    except OSError:
        if args.no_window:
            raise
        client = http.client.HTTPConnection(LOOPBACK,args.port,timeout=2)
        client.request('GET','/health')
        info = json.loads(client.getresponse().read(200))
        if info.get('app') != 'ChargeTime/local-v1':
            raise
        if info.get("version") == 4:
            # 不影响旧版手机采集，本窗口只开放密钥配置和只读查询。
            return run_coordinates(args.data_dir, 18764, False)
        if info.get("version") == 3:
            open_window('http://%s:%s/' % (LOOPBACK,args.port))
            raise RuntimeError("旧版电价雷达仍在运行。请在旧窗口右上角点击“退出程序”，再打开新版。")
        if info.get("version", 1) < 3:
            raise RuntimeError("旧版电价雷达仍在运行。请关闭所有旧版窗口，等待约 1 分钟后重新打开新版。")
        open_window('http://%s:%s/' % (LOOPBACK,args.port))
        return
    with server:
        server.host = "%s:%s" % server.server_address
        server.app = app = App(args.data_dir, not args.empty)
        url = "http://" + server.host + "/"
        if sys.stdout:
            print(url,flush=True)
        server.timeout = .5
        try:
            if not args.no_window:
                open_window(url)
            # 不根据窗口数量或最后一次请求时间判断是否退出。
            while not app.quit_replied.is_set():
                server.handle_request()
        finally:
            app.finishing.set()
            app.jobs.shutdown()


if __name__ == "__main__":
    try:
        run()
    except Exception as exc:
        if not getattr(sys,'frozen',False) or sys.stdout is not None:
            raise
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, str(exc), "电价雷达启动失败", 16)
