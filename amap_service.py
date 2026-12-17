"""坐标核验窗口与主程序共用的接口。只读站点，不启动手机采集。"""
from contextlib import closing
import re
import secrets
import sqlite3
import threading
import time

import amap_lookup
import amap_secret


class Coordinates:
    def __init__(self, home, *, standalone=False):
        self.home = home
        self.standalone = standalone
        self.db = home / "stations.sqlite3"
        self.lock = threading.Lock()
        self.attempts = 0
        self.successes = 0
        self.last_start = 0.0
        self.activity = time.monotonic()

    def _stations(self, sid=None):
        if not self.db.is_file():
            return []
        query = "SELECT id,name,address,kind AS type FROM stations"
        if sid is not None:
            query += " WHERE id=?"
        with closing(sqlite3.connect(self.db.resolve().as_uri()+"?mode=ro", uri=True, timeout=3)) as db:
            db.row_factory = sqlite3.Row
            return [dict(row) for row in db.execute(query+" ORDER BY id", () if sid is None else (sid,))]

    def _status(self):
        return dict(configured=amap_secret.has_key(self.home), standalone=self.standalone,
                    attempts=self.attempts, successes=self.successes)

    def api(self, name, obj):
        self.activity = time.monotonic()
        if name == "amap-status":
            return self._status()
        if name == "amap-stations":
            return {"stations": self._stations()}
        if not self.lock.acquire(blocking=False):
            raise ValueError("已有坐标操作正在进行，请稍后再试。")
        try:
            if name == "amap-clear":
                amap_secret.clear_key(self.home)
                return self._status()
            if name != "amap-query":
                raise ValueError("未知的坐标操作。")
            sid, city = obj.get("id"), obj.get("city")
            if type(sid) is not int or not 0 < sid < 2**63:
                raise ValueError("请选择一座站点。")
            if not isinstance(city, str) or not re.fullmatch(r"[\u3400-\u9fff]{2,32}", city):
                raise ValueError("请填写中文城市名称，例如南通市。")
            rows = self._stations(sid)
            if not rows:
                raise ValueError("站点已变动，请刷新后重新选择。")
            if not 1 <= len(rows[0]["name"]) <= 80:
                raise ValueError("高德搜索仅支持 1 至 80 个字符的站名。")
            replacing = "key" in obj
            value = obj.pop("key") if replacing else amap_secret.read_key(self.home)
            if not isinstance(value, str) or not re.fullmatch("[A-Za-z0-9]{32}", value.strip()):
                raise ValueError("请填写 32 位的高德 Web 服务 Key。")
            key = value.strip()
            # 串行且不自动重试，同一进程多个窗口也共享限速。
            delay = self.last_start + 0.6 - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            self.last_start = time.monotonic()
            self.attempts += 1
            try:
                result = amap_lookup.lookup(key, rows[0], city)
            except ValueError as exc:
                if key.casefold() not in str(exc).casefold():
                    raise
                raise ValueError("高德查询失败，请核对配置。") from None
            except Exception:
                raise ValueError("高德查询未完成，请检查网络和服务权限。") from None
            self.successes += 1
            if replacing:
                # 只有接口成功后才替换本机密文。零个候选也代表 Key 有效。
                amap_secret.save_key(self.home, key)
            return dict(self._status(), **result)
        finally:
            self.lock.release()


class CoordinateWindow:
    """旧版正在采集时也可单独核验，不初始化或迁移原站点库。"""
    def __init__(self, home):
        self.home = home
        self.token = secrets.token_urlsafe(32)
        self.coordinates = Coordinates(home, standalone=True)
        self.quit_replied = threading.Event()

    def api(self, name, obj):
        if name == "amap-close":
            self.quit_replied.set()
            return {"ok": True}
        return self.coordinates.api(name, obj)
