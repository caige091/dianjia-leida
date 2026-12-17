"""数据库离线回归测试，仅操作新建的临时目录。"""
import codecs
from contextlib import closing
from copy import deepcopy
import csv
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import storage


SEED = Path(__file__).resolve().parents[1] / "samples" / "amap-phone-2026-12-15.json"


class StorageTest(unittest.TestCase):
    def test_hour_boundaries_normalized_on_save_and_read(self):
        item = deepcopy(self.first)
        item["periods"][0]["end"] = "01:59"
        self.add(item)
        self.assertEqual(self.rows()[0]["periods"][0]["end"], "02:00")
        with sqlite3.connect(self.db) as db:
            sid, stamp, body = db.execute("SELECT station_id,observed_at,body FROM station_snapshots").fetchone()
            body = json.loads(body)
            body["periods"][0]["end"] = "01:59"
            db.execute("UPDATE station_snapshots SET body=? WHERE station_id=? AND observed_at=?",
                       (json.dumps(body), sid, stamp))
        self.assertEqual(storage.history(self.db, sid)[0]["periods"][0]["end"], "02:00")

    def test_midnight_end_is_stored_as_2400(self):
        item = deepcopy(self.first)
        item["periods"] = [dict(start="00:00", end="00:00", reference=.57,
                                electricity=.37, service=.20)]
        item["detailPrice"] = .57
        self.assertEqual(self.add(item), 1)
        self.assertEqual(self.rows()[0]["periods"][0]["end"], "24:00")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "local" / "prices.db"
        self.sample = json.loads(SEED.read_text(encoding="utf-8"))
        self.first, self.second = self.sample["stations"]
        storage.init_db(self.db)

    def add(self, *rows):
        return storage.import_data(self.db, {"stations": list(rows)})

    def rows(self):
        return storage.list_stations(self.db)

    def test_seed_only_once_and_delete_cascades(self):
        path = self.db.with_name("seed.db")
        storage.init_db(path, SEED)
        rows = storage.list_stations(path)
        self.assertEqual([len(r["periods"]) for r in rows], [7, 8])
        for row in rows:
            storage.delete_station(path, row["id"])
            self.assertEqual(storage.history(path, row["id"]), [])
        storage.init_db(path, SEED)
        self.assertEqual(storage.list_stations(path), [])
        with closing(sqlite3.connect(path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM station_snapshots").fetchone()[0], 0)

    def test_atomic_batch_invalid_row_and_collision(self):
        self.add(self.first)
        for broken in (dict(self.first, idleAtList=12), dict(self.first, totalDisplayed=0)):
            with self.assertRaisesRegex(ValueError, "第 2 条"):
                self.add(self.second, broken)
            self.assertEqual(len(self.rows()), 1)
            self.assertEqual(self.rows()[0]["idleAtList"], self.first["idleAtList"])

    def test_caller_controls_transaction_and_dedup(self):
        with closing(sqlite3.connect(self.db, isolation_level=None)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("BEGIN IMMEDIATE")
            self.assertTrue(storage.save_station(conn, self.first))
            self.assertFalse(storage.save_station(conn, self.first))
            self.assertEqual(self.rows(), [])
            conn.rollback()
            self.assertEqual(self.rows(), [])
            storage.save_station(conn, self.first)
            self.assertTrue(conn.in_transaction)
            conn.commit()
            self.assertEqual(self.rows()[0]["historyCount"], 1)

    def test_station_identity_and_favorite(self):
        self.assertEqual(self.add(self.first, self.first, dict(self.first, address="南通市另一处"),
                                  dict(self.first, type="慢充"), dict(self.first, source="其他来源")), 4)
        sid = self.rows()[0]["id"]
        storage.set_favorite(self.db, sid, True)
        self.assertEqual(self.add(self.first), 0)
        self.assertEqual([r["favorite"] for r in self.rows()], [True, False, False, False])
        storage.set_favorite(self.db, sid, False)
        self.assertFalse(self.rows()[0]["favorite"])
        for wrong in (True, 1.0, -1, 1 << 64, "1"):
            with self.assertRaises(ValueError):
                storage.delete_station(self.db, wrong)

    def test_history_chronology_backup_and_duplicates(self):
        newer = dict(self.first, observedAt="2026-12-16T01:29:00Z", idleAtDetail=5)
        same = dict(newer, observedAt="2026-12-16T09:29:00+08:00")
        self.assertEqual(self.add(newer, self.first, self.second, same), 3)
        row = self.rows()[0]
        self.assertEqual(row["historyCount"], 2)
        self.assertEqual(row["observedAt"], same["observedAt"])
        sid = row["id"]
        self.assertEqual([x["idleAtDetail"] for x in storage.history(self.db, sid)], [5, 12])
        storage.set_favorite(self.db, sid, True)
        backup = storage.backup_data(self.db)
        restored = self.db.with_name("restored.db")
        storage.init_db(restored)
        self.assertEqual(storage.import_data(restored, backup), 3)
        self.assertEqual(storage.import_data(restored, backup), 0)
        self.assertEqual(storage.backup_data(restored), backup)
        self.assertTrue(storage.list_stations(restored)[0]["favorite"])

    def test_equivalent_station_text_not_direction_or_number(self):
        a=dict(self.first, name="A 充电站（东门）", address="江苏省南通市崇川区中心路１号")
        b=dict(a, name="a充电站(东门)", address="崇川区 中心路1号", favorite=True)
        self.assertEqual(self.add(a,b),1)
        self.assertTrue(self.rows()[0]["favorite"])
        self.assertEqual(self.add(dict(b, address="崇川区中心路11号"),
                                  dict(b, name="A充电站(西门)"),
                                  dict(b, address="通州区中心路1号"),
                                  dict(b, type="超充"),dict(b,source="其他来源")),5)
        self.assertEqual(len(self.rows()),6)

    def test_v1_database_merge_preserves_history_and_conflicts(self):
        for conflict in (False,True):
            db=self.db.with_name("v1-"+str(conflict)+".db")
            self.add(self.first)
            with closing(sqlite3.connect(self.db)) as seed:
                original=seed.execute("SELECT body FROM station_snapshots").fetchone()[0]
            with closing(sqlite3.connect(db)) as conn, conn:
                conn.executescript("""
                    CREATE TABLE stations(id INTEGER PRIMARY KEY, source TEXT, name TEXT, address TEXT,
                                          kind TEXT, favorite INTEGER);
                    CREATE TABLE station_snapshots(station_id INTEGER REFERENCES stations(id) ON DELETE CASCADE,
                        observed_at TEXT, body TEXT, PRIMARY KEY(station_id,observed_at));
                """)
                for i,prefix in enumerate(["","江苏省南通市"],1):
                    conn.execute("INSERT INTO stations VALUES (?,?,?,?,?,?)",
                                 (i,'高德地图',self.first['name'],prefix+self.first['address'],'快充',i-1))
                    body=json.dumps(dict(json.loads(original),idleAtDetail=9)) if i==2 and conflict else original
                    conn.execute("INSERT INTO station_snapshots VALUES (?,?,?)",(i,self.first["observedAt"],body))
                conn.execute("INSERT INTO station_snapshots VALUES (2,?,?)",('2026-12-16T09:29:00+08:00',original))
            storage.init_db(db)
            storage.init_db(db)
            rows=storage.list_stations(db)
            self.assertEqual(len(rows),2 if conflict else 1)
            self.assertTrue(any(row['favorite'] for row in rows))
            self.assertEqual(sum(row["historyCount"] for row in rows),3 if conflict else 2)

    def test_last_minute_round_trip(self):
        fixtures = []
        for i, end in enumerate(("23:59", "24:00")):
            row = deepcopy(self.first)
            row.update(observedAt=f"2026-12-1{i}T23:59:59+08:00", detailPrice=0.76)
            row["periods"][-1]["end"] = end
            fixtures.append(row)
        last = deepcopy(fixtures[0])
        last.update(observedAt="2026-12-12T23:59:00+08:00", detailPrice=0.82)
        last["periods"].append(dict(start="23:59", end="24:00", reference=.82, electricity=.7, service=.12))
        self.assertEqual(self.add(*fixtures, last), 3)
        rows = storage.history(self.db, self.rows()[0]["id"])
        self.assertEqual([r["periods"][-1]["end"] for r in rows], ["24:00", "24:00", "24:00"])
        self.assertEqual(rows[0]["periods"][-1]["start"], "23:59")

    def test_preserve_first_minute_without_filling_midnight(self):
        item = deepcopy(self.first)
        item["periods"][0]["start"] = "00:01"
        self.assertEqual(self.add(item), 1)
        self.assertEqual(self.rows()[0]["periods"][0]["start"], "00:01")
        item.update(observedAt="2026-12-16T00:00:30+08:00", detailPrice=item["periods"][0]["reference"])
        with self.assertRaisesRegex(ValueError, "无法核对"):
            self.add(item)

    def test_time_table_must_be_complete_and_sum_exactly(self):
        for field, value in (("start", "00:02"), ("end", "02:01"), ("end", "01:58"),
                             ("end", "24:01"), ("end", "2:00"), ("service", 0.13),
                             ("service", True), ("electricity", "0.64"), ("reference", float("nan"))):
            with self.subTest(field=field, value=value):
                item = deepcopy(self.first)
                item["periods"][0][field] = value
                with self.assertRaises(ValueError):
                    self.add(item)
        for table in ([], self.first["periods"][:-1], self.first["periods"][1:]):
            with self.assertRaises(ValueError):
                self.add(dict(self.first, periods=table))
        self.assertEqual(self.rows(), [])

    def test_reject_invalid_json_values_and_size(self):
        for field, value in (("name", None), ("provider", ""), ("address", "x\nx"), ("type", "普通"),
                             ("observedAt", "2026-12-15T09:28:11"), ("observedAt", "2026-12-55T09:28:11Z"),
                             ("idleAtDetail", 63), ("idleAtList", -1), ("totalDisplayed", 62.5),
                             ("listPrice", 0.00001), ("detailPrice", 0.59), ("favorite", 1),
                             ("powerLabel", []), ("source", "\ud800")):
            with self.subTest(field=field):
                with self.assertRaises(ValueError):
                    self.add(dict(self.first, **{field: value}))
        with patch.object(storage, "MAX_IMPORT_BYTES", 100):
            with self.assertRaises(ValueError):
                self.add(self.first)
        self.assertEqual(self.rows(), [])

    def test_csv_uses_latest_preserves_decimals_and_escapes_formulas(self):
        old = dict(self.first, name="=5+6", address="＠地址", source="+来源", provider="-运营商")
        newer = deepcopy(old)
        newer["observedAt"] = "2026-12-17T09:00:00+08:00"
        newer["periods"][0].update(reference=.1234, electricity=.1001, service=.0233)
        self.add(old, newer)
        raw = storage.export_csv(self.db)
        self.assertTrue(raw.startswith(codecs.BOM_UTF8))
        records = list(csv.reader(io.StringIO(raw.decode("utf-8-sig"))))
        self.assertEqual(len(records), 8)
        row = records[1]
        self.assertEqual(row[14:17], ["0.1234", "0.1001", "0.0233"])
        self.assertTrue(all(row[i].startswith("'") for i in (0, 2, 3, 4)))
        self.assertEqual(self.rows()[0]["name"], "=5+6")


if __name__ == "__main__":
    unittest.main()
