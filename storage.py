"""本机站点库。每个采集时刻保留完整快照，收藏属于站点。"""
from contextlib import closing, contextmanager
import csv
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import io
import json
from pathlib import Path
import re
import sqlite3
import unicodedata

from station_identity import norm_address, norm_text
from samples.amap_ocr_check import round_hour_boundaries


MAX_IMPORT_BYTES = 32 * 1024 * 1024
CHINA = timezone(timedelta(hours=8))
SOURCE = "高德地图"
_AMOUNTS = ("reference", "electricity", "service")
_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS stations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        source TEXT NOT NULL, name TEXT NOT NULL, address TEXT NOT NULL, kind TEXT NOT NULL,
        identity_key TEXT,
        favorite INTEGER NOT NULL DEFAULT 0 CHECK (favorite IN (0,1)),
        UNIQUE(source, name, address, kind)
    )""",
    """CREATE TABLE IF NOT EXISTS station_snapshots (
        station_id INTEGER NOT NULL REFERENCES stations(id) ON DELETE CASCADE,
        observed_at TEXT NOT NULL, body TEXT NOT NULL,
        PRIMARY KEY(station_id, observed_at)
    ) WITHOUT ROWID""",
)


@contextmanager
def _open(db_path, *, initialize=False):
    try:
        with closing(sqlite3.connect(db_path, timeout=10)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            if initialize:
                conn.execute("PRAGMA journal_mode = WAL")
            with conn:
                yield conn
    except sqlite3.Error as exc:
        raise ValueError(f"站点数据库操作失败，{exc}") from exc


def _identity(source, name, address, kind):
    # 各字段保持独立。站名或地址中出现分隔符时也不会产生歧义。
    parts = (norm_text(source), norm_text(name), norm_address(address), norm_text(kind))
    return json.dumps(parts, ensure_ascii=False, separators=(",", ":"))


def _index_stations(conn):
    """与建表处于同一写事务。为旧站点补齐索引，只合并历史无冲突的等价组。"""
    if "identity_key" not in {r[1] for r in conn.execute("PRAGMA table_info(stations)")}:
        conn.execute("ALTER TABLE stations ADD COLUMN identity_key TEXT")
    # 旧库同一时刻可能有相互矛盾的记录，因此用非唯一索引，写入在事务中查重。
    conn.execute("CREATE INDEX IF NOT EXISTS stations_identity ON stations(identity_key)")
    old = conn.execute(
        "SELECT id,source,name,address,kind FROM stations WHERE identity_key IS NULL"
    ).fetchall()
    if not old:
        return
    conn.executemany("UPDATE stations SET identity_key=? WHERE id=?",
                     ((_identity(*r[1:]), r[0]) for r in old))
    groups = conn.execute("""
        SELECT identity_key,min(id),max(favorite) FROM stations
        GROUP BY identity_key HAVING count(*)>1
    """).fetchall()
    for identity, keep, favorite in groups:
        conflict = conn.execute("""
            SELECT 1 FROM stations s JOIN station_snapshots p ON p.station_id=s.id
            WHERE s.identity_key=? GROUP BY p.observed_at
            HAVING count(DISTINCT p.body)>1 LIMIT 1
        """, (identity,)).fetchone()
        if conflict:
            continue
        conn.execute("""
            INSERT INTO station_snapshots(station_id,observed_at,body)
            SELECT ?,p.observed_at,p.body FROM stations s JOIN station_snapshots p ON p.station_id=s.id
            WHERE s.identity_key=? AND s.id<>?
            ON CONFLICT(station_id,observed_at) DO NOTHING
        """, (keep, identity, keep))
        conn.execute("UPDATE stations SET favorite=? WHERE id=?", (favorite, keep))
        conn.execute("DELETE FROM stations WHERE identity_key=? AND id<>?", (identity, keep))


def init_db(db_path, seed_path=None):
    """仅第一次创建 stations 表时加载真机样本。主动清空后不再填充。"""
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    with _open(db_path, initialize=True) as conn:
        conn.execute("BEGIN IMMEDIATE")
        first = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='stations'"
        ).fetchone() is None
        for statement in _SCHEMA:
            conn.execute(statement)
        _index_stations(conn)
        if first and seed_path is not None:
            path = Path(seed_path)
            if path.stat().st_size > MAX_IMPORT_BYTES:
                raise ValueError("初始数据超过 32 MiB。")
            _import(conn, json.loads(path.read_text(encoding="utf-8-sig")))


def _text(value, field):
    if (not isinstance(value, str) or not value.strip() or len(value) > 512 or
            any(unicodedata.category(c) in ("Cc", "Cf", "Cs") for c in value)):
        raise ValueError(f"{field}为空、过长或含无效字符。")
    return value.strip()


def _amount(value, field):
    # 使用十进制校验，避免 0.37 + 0.20 之类的二进制舍入误差。
    if type(value) not in (int, float) or not 0 <= value < 10 ** 9:
        raise ValueError(f"{field}必须是有限非负金额。")
    number = Decimal(str(value))
    if number.as_tuple().exponent < -4:
        raise ValueError(f"{field}最多保留四位小数。")
    return number


def _minute(value):
    if not isinstance(value, str) or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]|24:00", value):
        raise ValueError("计费时段须使用 HH:MM 格式。")
    return int(value[:2]) * 60 + int(value[-2:])


def _timestamp(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?"
        r"(?:Z|[+-](?:0[0-9]|1[0-3]):[0-5][0-9]|[+-]14:00)", value
    ):
        raise ValueError("采集时间须包含日期、时分秒和时区。")
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(CHINA)
    except (ValueError, OverflowError) as exc:
        raise ValueError("采集时间无效。") from exc


def _periods(rows, now, detail_price):
    if not isinstance(rows, list) or not 1 <= len(rows) <= 1440:
        raise ValueError("缺少计费时段或时段过多。")
    if all(isinstance(row, dict) for row in rows):
        rows = round_hour_boundaries(rows)
    previous = 0
    result = []
    minute = now.hour * 60 + now.minute
    for i, row in enumerate(rows):
        if not isinstance(row, dict):
            raise ValueError("计费时段格式错误。")
        start, end = _minute(row.get("start")), _minute(row.get("end"))
        if i == len(rows) - 1 and end == 0:
            end = 1440
            row = dict(row, end="24:00")
        if i == 0 and start == 1:
            if minute == 0:
                raise ValueError("价目表从 00:01 开始，无法核对 00:00 采集的单价。")
            previous = 1
        if start != previous or end <= start:
            raise ValueError("计费时段须从 00:00 或 00:01 开始，按顺序连续且不重叠。")
        previous = end
        prices = {k: _amount(row.get(k), k) for k in _AMOUNTS}
        if prices["reference"] != prices["electricity"] + prices["service"]:
            raise ValueError(f"{row['start']} 电费与服务费的和不等于参考价。")
        # 只有最后一段的 23:59 包含该分钟，保留页面原文用于展示和导出。
        until = 1440 if i == len(rows) - 1 and end == 1439 else end
        if start <= minute < until and prices["reference"] != detail_price:
            raise ValueError("采集时的详情单价与相应时段参考价不一致。")
        result.append({"start": row["start"], "end": row["end"],
                       **{k: float(v) for k, v in prices.items()}})
    if previous not in (1439, 1440):
        raise ValueError("价目表未覆盖全天，最后一段须至 23:59 或 24:00。")
    return result


def _validated(station, source):
    if not isinstance(station, dict):
        raise ValueError("站点记录须为对象。")
    kind = station.get("type")
    if kind not in ("快充", "慢充", "超充", "未标注"):
        raise ValueError("不支持的充电类型。")
    key = (_text(source, "来源"), _text(station.get("name"), "站名"),
           _text(station.get("address"), "地址"), kind)
    now = _timestamp(station.get("observedAt"))
    power = station.get("powerLabel")
    body = {"provider": _text(station.get("provider"), "运营商"),
            "powerLabel": _text(power, "功率") if power is not None else None}
    for field in ("totalDisplayed", "idleAtDetail", "idleAtList"):
        value = station.get(field)
        if field in station and value is None:
            body[field] = None
            continue
        maximum = body.get("totalDisplayed", 10 ** 7)
        if type(value) is not int or maximum is None or not 0 <= value <= maximum:
            raise ValueError("桩数或空闲数无效。")
        body[field] = value
    if body["totalDisplayed"] == 0:
        raise ValueError("桩数必须大于零。")
    detail = _amount(station.get("detailPrice"), "详情单价")
    body["detailPrice"] = float(detail)
    body["listPrice"] = float(_amount(station.get("listPrice"), "列表单价"))
    body["periods"] = _periods(station.get("periods"), now, detail)
    return key, now.isoformat(), json.dumps(body, ensure_ascii=False, separators=(",", ":"))


def find_station_id(conn, name, address, kind, source=SOURCE):
    """按与保存时相同的站点标识查找。历史冲突时优先匹配原始文字。"""
    key = (source, name, address, kind)
    row = conn.execute("""
        SELECT id FROM stations WHERE identity_key=?
        ORDER BY (source=? AND name=? AND address=? AND kind=?) DESC,id LIMIT 1
    """, (_identity(*key), *key)).fetchone()
    return row[0] if row else None


def save_station(conn, station, source=SOURCE):
    """使用调用方事务保存一条快照。新增返回 True，完全重复返回 False，不提交。"""
    key, observed, body = _validated(station, source)
    favorite = station.get("favorite", False)
    if type(favorite) is not bool:
        raise ValueError("收藏标记须为布尔值。")
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    sid = find_station_id(conn, key[1], key[2], key[3], key[0])
    if sid is None:
        sid = conn.execute(
            "INSERT INTO stations(source,name,address,kind,identity_key,favorite) VALUES(?,?,?,?,?,?)",
            (*key, _identity(*key), favorite),
        ).lastrowid
    else:
        existing = conn.execute("""
            SELECT s.id,p.body FROM stations s JOIN station_snapshots p ON p.station_id=s.id
            WHERE s.identity_key=? AND p.observed_at=? ORDER BY s.id=? DESC,s.id LIMIT 1
        """, (_identity(*key), observed, sid)).fetchone()
        if existing:
            if existing[1] != body:
                raise ValueError(f"{key[1]} 在同一采集时间已有不同数据。")
            sid = existing[0]
        # 导入备份时只恢复收藏，普通采集和旧备份不会清除本机收藏。
        if favorite:
            conn.execute("UPDATE stations SET favorite=1 WHERE id=?", (sid,))
        if existing:
            return False
    conn.execute("INSERT INTO station_snapshots(station_id,observed_at,body) VALUES(?,?,?)",
                 (sid, observed, body))
    return True


def _import(conn, payload):
    if not isinstance(payload, dict) or not isinstance(payload.get("stations"), list):
        raise ValueError("请选择含 stations 数组的真机记录或备份 JSON。")
    if type(payload.get("formatVersion", 1)) is not int or payload.get("formatVersion", 1) != 1:
        raise ValueError("备份版本不支持。")
    if payload.get("priceUnit", "元/度") != "元/度":
        raise ValueError("仅支持以元/度计价的数据。")
    source = _text(payload.get("sourceName", SOURCE), "来源")
    count = 0
    for i, station in enumerate(payload["stations"], 1):
        try:
            if not isinstance(station, dict):
                raise ValueError("站点记录须为对象。")
            count += save_station(conn, station, station.get("source", source))
        except ValueError as exc:
            raise ValueError(f"第 {i} 条记录有误，{exc}") from exc
    return count


def import_data(db_path, payload):
    try:
        size = len(json.dumps(payload, ensure_ascii=False, allow_nan=False,
                              separators=(",", ":")).encode("utf-8"))
    except (ValueError, TypeError, RecursionError, OverflowError) as exc:
        raise ValueError("导入内容不是有效的 JSON 数据。") from exc
    if size > MAX_IMPORT_BYTES:
        raise ValueError("请将文件拆分至每份不超过 32 MiB。")
    with _open(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        return _import(conn, payload)


def _check_id(station_id):
    if type(station_id) is not int or not 0 < station_id < 2 ** 63:
        raise ValueError("站点编号无效。")


def _load(db_path, *, latest=False, station_id=None):
    where = "" if station_id is None else "WHERE station_id=?"
    limit = "AND p.observed_at=t.latest" if latest else ""
    query = f"""
        WITH totals AS (
            SELECT station_id, max(observed_at) AS latest, count(*) AS n
            FROM station_snapshots {where} GROUP BY station_id
        )
        SELECT s.id,s.source,s.name,s.address,s.kind AS type,s.favorite,
               t.n AS historyCount,p.observed_at AS observedAt,p.body
        FROM totals t JOIN stations s ON s.id=t.station_id
        JOIN station_snapshots p ON p.station_id=s.id {limit}
        ORDER BY s.id, p.observed_at DESC
    """
    result = []
    with _open(db_path) as conn:
        for row in conn.execute(query, () if station_id is None else (station_id,)):
            data = dict(row)
            data["favorite"] = bool(data["favorite"])
            data.update(json.loads(data.pop("body")))
            if "periods" in data:
                data["periods"] = round_hour_boundaries(data["periods"])
            result.append(data)
    return result


def list_stations(db_path):
    return _load(db_path, latest=True)


def history(db_path, station_id):
    _check_id(station_id)
    return _load(db_path, station_id=station_id)


def set_favorite(db_path, station_id, favorite):
    _check_id(station_id)
    if type(favorite) is not bool:
        raise ValueError("收藏标记须为布尔值。")
    with _open(db_path) as conn:
        if conn.execute("UPDATE stations SET favorite=? WHERE id=?", (favorite, station_id)).rowcount != 1:
            raise ValueError("站点不存在。")


def delete_station(db_path, station_id):
    _check_id(station_id)
    with _open(db_path) as conn:
        if conn.execute("DELETE FROM stations WHERE id=?", (station_id,)).rowcount != 1:
            raise ValueError("站点不存在。")


def backup_data(db_path):
    rows = _load(db_path)
    for row in rows:
        del row["id"], row["historyCount"]
    return {"formatVersion": 1, "priceUnit": "元/度", "stations": rows}


def _cell(value):
    if isinstance(value, str) and unicodedata.normalize("NFKC", value).lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def _money(value):
    return format(value, ".4f").rstrip("0").rstrip(".") if round(value, 2) != value else format(value, ".2f")


def export_csv(db_path):
    buf = io.StringIO(newline="")
    writer = csv.writer(buf)
    writer.writerow(["来源", "采集时间（北京时间）", "站名", "地址", "运营商", "类型", "总数（页面显示）",
                     "列表空闲", "详情空闲", "功率与电压", "列表单价", "详情单价", "时段开始", "时段结束",
                     "参考价（元/度）", "电费（元/度）", "服务费（元/度）", "收藏", "历史记录数"])
    for row in list_stations(db_path):
        common = [row["source"], row["observedAt"][:-6].replace("T", " "), row["name"], row["address"],
                  row["provider"], row["type"], row["totalDisplayed"], row["idleAtList"],
                  row["idleAtDetail"], row["powerLabel"], _money(row["listPrice"]), _money(row["detailPrice"])]
        for p in row["periods"]:
            cells = [*common, p["start"], p["end"], *(_money(p[k]) for k in _AMOUNTS),
                     "是" if row["favorite"] else "否", row["historyCount"]]
            writer.writerow(map(_cell, cells))
    return buf.getvalue().encode("utf-8-sig")
