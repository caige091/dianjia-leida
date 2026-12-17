"""高德前台列表采集。每站数据与任务检查点在同一个 SQLite 事务内提交。"""
from contextlib import contextmanager
from datetime import datetime
import re
import sqlite3
import subprocess
import threading
from xml.etree.ElementTree import ParseError

from amap_phone_test import CoveredTitle, Phone, SlowCharge, adb, bounds, cards, is_list, label, round_trip
from station_identity import norm_text
import storage


_SCHEMA = """
CREATE TABLE IF NOT EXISTS job_runs(
  id INTEGER PRIMARY KEY, state TEXT NOT NULL, target INTEGER NOT NULL,
  done INTEGER NOT NULL DEFAULT 0, failed INTEGER NOT NULL DEFAULT 0,
  pages INTEGER NOT NULL DEFAULT 0, current TEXT NOT NULL DEFAULT '',
  message TEXT NOT NULL DEFAULT '', updated TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS job_items(
  job INTEGER NOT NULL REFERENCES job_runs(id), item TEXT NOT NULL,
  success INTEGER NOT NULL, PRIMARY KEY(job,item)
);
CREATE TABLE IF NOT EXISTS job_events(
  id INTEGER PRIMARY KEY, job INTEGER NOT NULL REFERENCES job_runs(id),
  time TEXT NOT NULL, message TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS job_recent ON job_events(job,id);
CREATE TABLE IF NOT EXISTS job_skips(
  job INTEGER NOT NULL REFERENCES job_runs(id), item TEXT NOT NULL,
  PRIMARY KEY(job,item)
);
"""


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _latest(db):
    return db.execute("SELECT * FROM job_runs ORDER BY id DESC LIMIT 1").fetchone()


def _update(db, job, message, **values):
    # 字段名只来自本模块的关键字参数。
    stamp = _now()
    values.update(message=message, updated=stamp)
    fields = ", ".join(f"{field}=?" for field in values)
    db.execute(f"UPDATE job_runs SET {fields} WHERE id=?", (*values.values(), job))
    db.execute("INSERT INTO job_events(job,time,message) VALUES (?,?,?)",
               (job, stamp[11:], message))


def _identity(row):
    # 采集只看完整站名。站点库仍保留地址、类型和历史记录。
    return norm_text(row["name"])


def _type_matches(expected, actual):
    return expected is None or expected == actual or {expected,actual} <= {"快充","超充"}


def _inspect(nodes, *, exact_positions=False):
    """只在能确定是充电站结果页时继续操作，忽略不支持的卡片。"""
    texts = [label(n) for n in nodes]
    if not is_list(texts):
        raise ValueError("请解锁手机并打开高德地图的充电站搜索结果列表。")
    if any(re.search(r"请先登录|请完成.{0,8}验证|安全验证|滑动验证|操作过于频繁|访问过于频繁|"
                     r"网络异常|网络连接失败|加载失败|确认支付|立即支付", s) for s in texts):
        raise ValueError("请先在手机上处理页面提示，恢复原搜索列表后继续。")
    end = any(re.fullmatch(r"(?:已(?:经)?到底|没有更多(?:结果|数据)?|暂无(?:更多)?结果|未找到相关结果)[啦了~。！! ]*",
                           s) for s in texts)
    anchors = [(s, bounds(n) if exact_positions else bounds(n)[1] // 48) for n, s in zip(nodes, texts)
               if "充电站" in s and "搜索框" not in s and n.get("clickable") == "true"]
    try:
        pairs = [(row, title) for row, title in cards(nodes) if row["type"] != "慢充"]
    except ValueError as exc:
        if "完整站点卡片" not in str(exc) or not (end or anchors):
            raise
        pairs = []
    names = tuple((_identity(row), bounds(title)) if exact_positions else _identity(row)
                  for row, title in pairs)
    return [r for r, _ in pairs], (tuple(anchors), names), end


class _Interrupted(Exception):
    pass


class _Device:
    """停止时阻止向手机发送下一步输入。暂停则完成正在处理的站点。"""
    def __init__(self, phone, interrupt):
        self.phone = phone
        self.interrupt = interrupt

    def _check(self):
        if self.interrupt.is_set():
            raise _Interrupted

    def read(self):
        self._check()
        return self.phone.read()

    def tap(self, *args):
        self._check()
        self.phone.tap(*args)

    def back(self):
        self._check()
        self.phone.back()

    def clock(self):
        self._check()
        return self.phone.clock()

    def scroll_detail(self, nodes):
        self._check()
        self.phone.scroll_detail(nodes)
        self._check()

    def wait_page(self, *args):
        self._check()
        return self.phone.wait_page(*args)

    def next_screen(self, nodes):
        return self._scroll(nodes, .72, .49, 1200)

    def reveal_title(self, nodes):
        return self._scroll(nodes, .44, .64, 1050)

    def _scroll(self, nodes, start, end, duration):
        width = max(bounds(n)[2] for n in nodes)
        height = max(bounds(n)[3] for n in nodes)
        if height <= width:
            raise ValueError("请保持手机竖屏，打开充电站列表。")
        x = str(int(.46 * width))
        self.phone.foreground()
        self._check()
        adb(*self.phone.target, "shell", "input", "swipe", x, str(int(start * height)),
            x, str(int(end * height)), str(duration))
        if self.interrupt.wait(1):
            raise _Interrupted
        # 列表已出现时惯性滚动可能尚未结束。比较相邻两次的站名、位置，
        # 忽略持续变化的空闲数，只返回最后一次读取的控件。
        previous = None
        for attempt in range(4):
            if attempt and self.interrupt.wait(.35):
                raise _Interrupted
            current = self.read()
            if not is_list(map(label, current)):
                previous = None
                continue
            _, signature, at_end = _inspect(current, exact_positions=True)
            frame = (signature, at_end)
            if frame == previous and (signature[0] or at_end):
                return current
            previous = frame
        raise ValueError("翻页后未确认充电站列表已停稳，未点击。请恢复列表后继续。")


class Collector:
    """一台电脑同一数据库只运行一个采集器，启动时不会自动连接设备。"""
    def __init__(self, db_path, phone_factory=Phone):
        self.path = db_path
        self.phone_factory = phone_factory
        self.lock = threading.RLock()
        self._thread = None
        self._pause = threading.Event()
        self._stop = threading.Event()
        self._closed = False
        with self._db() as db:
            db.executescript(_SCHEMA)
            if "refresh" not in {r[1] for r in db.execute("PRAGMA table_info(job_runs)")}:
                db.execute("ALTER TABLE job_runs ADD COLUMN refresh INTEGER NOT NULL DEFAULT 0")
            if "station_id" not in {r[1] for r in db.execute("PRAGMA table_info(job_items)")}:
                db.execute("ALTER TABLE job_items ADD COLUMN station_id INTEGER")
            old = _latest(db)
            if old and old["state"] in ("running", "pausing"):
                _update(db, old["id"], "上一次采集被中断。请恢复原搜索列表后继续。",
                        state="paused", current="")

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=8)
        db.row_factory = sqlite3.Row
        db.create_function("norm", 1, norm_text, deterministic=True)
        try:
            db.execute("PRAGMA foreign_keys=ON")
            with db:
                yield db
        finally:
            db.close()

    def status(self):
        with self.lock, self._db() as db:
            last = _latest(db)
            if last is None:
                return dict(state="idle", id=None, limit=0, done=0, failed=0, pages=0, skipped=0, refresh=False,
                            current="", message="等待开始采集", logs=[], updated="")
            result = dict(last)
            result["refresh"] = bool(last["refresh"])
            result["skipped"] = db.execute("SELECT count(*) FROM job_skips WHERE job=?", (last["id"],)).fetchone()[0]
            result["limit"] = result.pop("target")
            result["logs"] = [dict(r) for r in db.execute(
                "SELECT time,message FROM job_events WHERE job=? ORDER BY id DESC LIMIT 50",
                (last["id"],))]
            return result

    def start(self, limit=0, *, refresh=False):
        if type(refresh) is not bool:
            raise ValueError("更新选项无效。")
        if type(limit) is not int or not 0 <= limit <= 2**63 - 1:
            raise ValueError("请输入非负整数，0 表示采集到列表末尾。")
        return self._launch(limit, refresh)

    def resume(self):
        return self._launch(None)

    def _launch(self, limit, refresh=False):
        with self.lock:
            if self._closed:
                raise ValueError("程序正在关闭。")
            with self._db() as db:
                last = _latest(db)
                state = last["state"] if last else "idle"
                if limit is None:
                    if state not in ("paused", "error"):
                        raise ValueError("没有可以继续的任务。")
                    job = last["id"]
                    _update(db, job, "继续采集，已处理的站点会自动跳过。", state="running", current="")
                else:
                    if state not in ("completed", "stopped", "idle"):
                        raise ValueError("请先继续或结束当前任务。")
                    job = db.execute("INSERT INTO job_runs(state,target,updated,refresh) VALUES ('running',?,?,?)",
                                     (limit, _now(), int(refresh))).lastrowid
                    _update(db, job, "正在连接手机，检查高德充电站列表。")
            self._pause.clear()
            self._stop.clear()
            self._thread = threading.Thread(target=self._worker, args=(job,), name="amap-collector", daemon=True)
            self._thread.start()
            return self.status()

    def pause(self):
        with self.lock:
            with self._db() as db:
                last = _latest(db)
                if not last or last["state"] != "running":
                    raise ValueError("当前没有运行中的任务。")
                _update(db, last["id"], "正在暂停，当前操作完成后保留进度。", state="pausing")
            self._pause.set()
            return self.status()

    def stop(self):
        with self.lock:
            with self._db() as db:
                last = _latest(db)
                if not last or last["state"] not in ("running", "pausing", "paused", "error"):
                    raise ValueError("没有可以结束的任务。")
                if last["state"] in ("paused", "error"):
                    _update(db, last["id"], "已结束任务，已入库的站点仍可查询。", state="stopped", current="")
                else:
                    _update(db, last["id"], "正在停止采集。", state="pausing")
                    self._stop.set()
            return self.status()

    def wait_until_idle(self):
        """主动退出时等待暂停完成，等待过程中仍允许查询进度。"""
        with self.lock:
            thread = self._thread
        if thread:
            thread.join()

    def shutdown(self):
        with self.lock:
            self._closed = True
            thread = self._thread
            self._stop.set()
        if thread:
            thread.join(timeout=5)

    def _worker(self, job):
        state, message = "completed", ""
        try:
            message = self._collect(job)
        except _Interrupted:
            pass
        except Exception as exc:
            state = "error"
            if isinstance(exc, FileNotFoundError):
                message = "未找到 adb.exe，请配置 Android SDK 的 platform-tools。"
            elif isinstance(exc, (subprocess.TimeoutExpired, ParseError)):
                message = "手机未响应或页面加载不完整，请检查连接并恢复原列表后继续。"
            elif isinstance(exc, sqlite3.Error):
                message = f"保存失败，请检查数据库和磁盘。{exc}"
            else:
                message = str(exc) or "读取异常，请检查手机连接和页面后继续。"
        with self.lock, self._db() as db:
            if self._stop.is_set():
                state, message = ("paused", "程序关闭，进度已保留。") if self._closed else (
                    "stopped", "已结束任务，已入库的站点仍可查询。")
            elif self._pause.is_set() and state != "error":
                state, message = "paused", "采集已暂停。重新打开原列表即可继续。"
            elif state == "completed":
                skipped = db.execute("SELECT count(*) FROM job_skips WHERE job=?", (job,)).fetchone()[0]
                if skipped:
                    message += f" 共跳过 {skipped} 项，已保存 {_latest(db)['done']} 座站。"
            _update(db, job, message, state=state, current="")

    def _collect(self, job):
        with self._db() as db:
            last = _latest(db)
            target, pages, refresh = last["target"], last["pages"], bool(last["refresh"])
            processed = last["done"] + last["failed"]
            # 旧断点使用与屏幕位置有关的哈希。通过已入库站点还原名称，无需改写旧数据。
            seen = {_identity(r) if r["name"] else r["item"] for r in db.execute("""
                SELECT i.item,s.name FROM job_items i LEFT JOIN stations s ON s.id=i.station_id
                WHERE i.job=?""", (job,))}
            saved = set() if refresh else {_identity(r) for r in db.execute("SELECT name FROM stations")}
            skipped = {r[0] for r in db.execute("SELECT item FROM job_skips WHERE job=?", (job,))}
        adjusted = set()
        if target and processed >= target:
            return "已达到本次设置的站点数。"
        def retry_tree(message, delay):
            self._progress(job, message)
            if self._stop.wait(delay):
                raise _Interrupted

        device = self.phone_factory()
        if isinstance(device, Phone):
            device.on_tree_retry = retry_tree
        phone = _Device(device, self._stop)
        nodes = phone.read()
        # 不保存坐标。重启时重新识别当前界面，依靠持久化的站点键跳过已提交记录。
        screens = set()
        repeats = 0
        fresh_page = True
        while not (self._pause.is_set() or self._stop.is_set()):
            rows, signature, at_end = _inspect(nodes)
            keyed = [(_identity(r), r) for r in rows]
            if fresh_page:
                repeats = repeats + 1 if signature in screens else 0
                screens.add(signature)
                if repeats >= 2:
                    return "连续两次翻页未发现新卡片，已结束本次列表采集。"
                if not repeats:
                    pages += 1
                    self._progress(job, f"正在检查第 {pages} 屏，共 {len(rows)} 张可读卡片。", pages=pages)
                    for k, r in keyed:
                        if k in seen and k not in skipped:
                            self._skip(job, k, r["name"], "已在本任务处理")
                            skipped.add(k)
                fresh_page = False
            item = next(((k, r) for k, r in keyed if k not in seen and k not in skipped), None)
            if item is None:
                if at_end:
                    return "已读到当前搜索列表末尾。"
                if self._pause.is_set():
                    break
                nodes = phone.next_screen(nodes)
                fresh_page = True
                continue
            key, row = item
            name = row["name"]
            if key in saved:
                self._skip(job, key, name, "已保存同名站点")
                skipped.add(key)
                continue
            note = "（列表未标注类型，进入详情核对）" if not row["type"] else ""
            if not self._progress(job, f"正在读取 {name}{note}", current=name):
                break
            try:
                station, nodes = round_trip(phone, nodes, name)
                reason = ""
            except SlowCharge:
                self._skip(job, key, name, "详情或价目表标明慢充")
                skipped.add(key)
                nodes = phone.read()
                continue
            except CoveredTitle:
                if key in adjusted:
                    raise ValueError(f"{name} 的站名仍被遮挡，未点击。请将它移到屏幕中部后继续。")
                adjusted.add(key)
                if not self._progress(job, f"站名被顶部栏遮挡，正在回滑定位 {name}", current=name):
                    break
                nodes = phone.reveal_title(nodes)
                # 位置变化后重新识别和去重，不复用旧坐标。
                continue
            except ValueError as exc:
                if "已返回列表，未保存异常站点" not in str(exc):
                    raise
                reason = str(exc)
                station = None
                nodes = phone.read()
                _inspect(nodes)
            if not self._commit(job, key, row, station, reason, refresh):
                skipped.add(key)
                continue
            seen.add(key)
            processed += 1
            if sum(k == key for k, _ in keyed) > 1:
                self._skip(job, key, name, "同屏重复卡片")
                skipped.add(key)
            if target and processed >= target:
                return "已达到本次设置的站点数。"
        return ""

    def _progress(self, job, message, **values):
        with self.lock:
            if self._pause.is_set() or self._stop.is_set():
                return False
            with self._db() as db:
                _update(db, job, message, **values)
            return True

    def _skip(self, job, key, name, reason):
        with self.lock, self._db() as db:
            self._record_skip(db, job, key, name, reason)

    @staticmethod
    def _record_skip(db, job, key, name, reason):
        if db.execute("INSERT OR IGNORE INTO job_skips(job,item) VALUES(?,?)",(job,key)).rowcount:
            action = "跳过" if "慢充" in reason else "去重跳过"
            _update(db, job, f"{action} {name}（{reason}）。", current="")

    def _commit(self, job, key, row, station, reason, refresh):
        name = row["name"]
        sid = None
        with self.lock, self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if station is not None:
                if (station["name"] != name or station["type"] == "慢充"
                        or not _type_matches(row["type"],station["type"])):
                    raise ValueError("返回站点与目标不匹配，未写入数据。")
                args = (name, station["address"], station["type"])
                sid = storage.find_station_id(db, *args)
                if not refresh and db.execute(
                        "SELECT 1 FROM stations WHERE norm(name)=? LIMIT 1", (key,)).fetchone():
                    self._record_skip(db, job, key, name, "已在本机保存")
                    return False
                added = storage.save_station(db, station, source=storage.SOURCE)
                if sid is None:
                    sid = storage.find_station_id(db, *args)
                if not added:
                    self._record_skip(db, job, key, name, "同一采集时刻的记录已存在")
                    return False
                message = f"已保存 {name}，{len(station['periods'])} 个时段。"
                db.execute("UPDATE job_runs SET done=done+1 WHERE id=?", (job,))
            else:
                message = f"跳过 {name}。{reason}"
                db.execute("UPDATE job_runs SET failed=failed+1 WHERE id=?", (job,))
            db.execute("INSERT INTO job_items(job,item,success,station_id) VALUES (?,?,?,?)",
                       (job, key, int(station is not None), sid))
            _update(db, job, message, current="")
            return True
