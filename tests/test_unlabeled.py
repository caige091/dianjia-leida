"""列表无标签时，按站点详情和价目表补齐类型及数量。"""
import csv
import io
from pathlib import Path
import tempfile
import unittest

from test_collector import _node, _page, FIRST, SECOND, ReplayPhone
from test_reference import ReferencePhone, NAME
import amap_phone_test as app
from collector import Collector, _inspect, _type_matches
import storage
from test_provider import StarPhone, NAME as STAR_NAME


def unlabel(page, keep_counts=False):
    for n in page:
        s = app.label(n)
        if s in app.KINDS or (not keep_counts and s.startswith("空")):
            n.set("text", "")


def no_badge():
    phone = ReferencePhone()
    unlabel(phone.pages[0])
    return phone


class UnlabeledTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "test.db"
        storage.init_db(self.db)

    def run_job(self, phone):
        task = Collector(self.db, phone_factory=lambda:phone)
        try:
            task.start(1)
            task._thread.join(4)
            state = task.status()
            self.assertEqual(state["state"], "completed", state)
            return state
        finally:
            task.shutdown()

    def test_no_markers_on_entire_screen(self):
        page = _page([FIRST, SECOND], end=True)
        unlabel(page)
        rows, _, end = _inspect(page)
        self.assertTrue(end)
        self.assertEqual([r["name"] for r in rows], [FIRST, SECOND])
        self.assertTrue(all(r["type"] is r["idle"] is r["totalDisplayed"] is None for r in rows))
        for n in page:
            if app.label(n) == "/度":
                n.set("text", "")
        self.assertEqual(_inspect(page)[0], [])

    def test_fill_from_detail_and_skip_saved_without_tapping(self):
        phone = no_badge()
        self.assertEqual(self.run_job(phone)["done"], 1)
        row, = storage.list_stations(self.db)
        self.assertEqual((row["type"], row["idleAtList"], row["idleAtDetail"],
                          row["totalDisplayed"]), ("快充", None, 1, 1))
        self.assertEqual(self.run_job(phone)["skipped"], 1)
        self.assertEqual(len(phone.taps), 2)

    def test_missing_badge_only_preserves_explicit_full_count(self):
        phone = ReferencePhone()
        unlabel(phone.pages[0], keep_counts=True)
        phone.pages[0][1][3].set("text","已满0/1")
        phone.pages[1][8].set("text", "")
        phone.pages[2][2].set("text", "超充")
        result, _ = app.round_trip(phone,phone.read(),NAME)
        self.assertEqual((result["type"],result["idleAtList"],result["totalDisplayed"]),("超充",0,1))

    def test_price_only_type_or_none_retains_rates_and_null_counts(self):
        for marker, expected in [("超充","超充"), ("", "未标注")]:
            phone = no_badge()
            del phone.pages[1][8:13]
            phone.pages[2][2].set("text",marker)
            row, _ = app.round_trip(phone,phone.read(),NAME)
            self.assertEqual((row["type"], row["totalDisplayed"], row["idleAtDetail"]),
                             (expected, None, None))
            self.assertEqual([p["reference"] for p in row["periods"]],[.85,.95])
        self.assertEqual(storage.import_data(self.db, {"stations":[row]}), 1)
        self.assertEqual(storage.import_data(self.db, storage.backup_data(self.db)), 0)
        csv_rows = list(csv.reader(io.StringIO(storage.export_csv(self.db).decode("utf-8-sig"))))
        self.assertEqual(csv_rows[1][5:9],["未标注","","",""])
        self.assertIsNone(storage.list_stations(self.db)[0]["totalDisplayed"])

    def test_late_slow_marker_excluded_without_failure(self):
        for at in ("detail","prices"):
            phone = no_badge()
            phone.pages[1][8].set("text", "慢充" if at=="detail" else "")
            phone.pages[2][2].set("text", "慢充")
            status = self.run_job(phone)
            self.assertEqual((status["skipped"],status["done"],status["failed"]),(1,0,0))
            self.assertEqual(len(phone.taps), 1 if at=="detail" else 2)
            self.assertEqual(phone.index, 0)
            self.assertFalse(storage.list_stations(self.db))

    def test_only_trend_label_gives_type(self):
        # 易家桥站的电站信息中没有桩数，唯一类型提示在趋势图标题旁。
        for kind in ("慢充", "快充", "超充"):
            phone = ReplayPhone()
            unlabel(phone.pages[0])
            name = app.cards(phone.read())[0][0]["name"]
            phone.pages[1] = [n for n in phone.pages[1] if app.label(n) not in
                              {"快充","空闲","12","/62","160.0kW|1000V"}]
            for n in phone.pages[1]:
                if app.label(n) == "快充价格":
                    n.set("text",kind+"价格")
            phone.pages[2][0].set("text",kind)
            if kind == "慢充":
                with self.assertRaises(app.SlowCharge):
                    app.round_trip(phone, phone.read(), name)
                self.assertEqual(len(phone.taps),1)
            else:
                result,_ = app.round_trip(phone, phone.read(), name)
                self.assertEqual(result["type"],kind)
                self.assertIsNone(result["totalDisplayed"])
            self.assertEqual(phone.index,0)

    def test_multi_type_still_excluded(self):
        phone = no_badge()
        phone.pages[1][12:12] = [_node("超充空1/2",(20,1600,350,1650))]
        with self.assertRaisesRegex(ValueError,"多组桩数"):
            app.round_trip(phone, phone.read(), NAME)
        self.assertEqual(phone.index,0)

    def test_fast_and_super_disagreement_is_saved_as_fast(self):
        phone=StarPhone()
        # 列表标快充，详情和价目表标超充，按快充归档。
        for n in phone.pages[0]:
            if app.label(n)=="超充": n.set("text","快充")
        row, _=app.round_trip(phone,phone.read(),STAR_NAME)
        self.assertEqual(row["type"],"快充")
        self.assertTrue(_type_matches("超充","快充"))
        self.assertEqual(phone.index,0)

    def test_two_types_on_same_page_remain_ambiguous(self):
        with self.assertRaisesRegex(ValueError,"多种充电类型"):
            app._resolve_kind("未标注",["快充","超充"])
        self.assertEqual(app._resolve_kind("超充",["快充"]),"快充")
        self.assertEqual(app._resolve_kind("快充",["超充"]),"快充")

    def test_no_station_section_requires_header_and_price(self):
        phone = no_badge()
        del phone.pages[1][6:13]
        texts = [app.label(n) for n in phone.pages[1]]
        self.assertIsNone(app._detail_title("其他充电站",texts))
        self.assertIsNone(app._detail_title(NAME,texts[:6]+["相似服务推荐"]+texts[6:]))
        station, _ = app.round_trip(phone, phone.read(), NAME)
        self.assertEqual((station["type"], station["totalDisplayed"]), ("快充", None))
        self.assertEqual(phone.index,0)

    def test_detail_reports_only_total(self):
        phone = no_badge()
        phone.pages[1][8:12] = [_node("快充共12个",(56,1500,450,1650))]
        station, _ = app.round_trip(phone, phone.read(), NAME)
        self.assertEqual((station["totalDisplayed"], station["idleAtDetail"]), (12, None))

    def test_binjianghui_price_page_supplies_type(self):
        phone = no_badge()
        name = "滴滴充电汽车充电站(南通市崇川区滨江荟地下一层充电站)"
        for n in phone.pages[0] + phone.pages[1]:
            n.set("text",app.label(n).replace(NAME,name).replace("0.85","0.90"))
        del phone.pages[1][8:13]
        phone.pages[2] = [_node(s,(50,100,600,180)) for s in (
            "快充","00:00-23:59","最低","参考价¥","0",".90","/度","当前计费时段",
            "电费: ¥","0",".78","/度","|","服务费: ¥","0",".12","/度",
            "充电费用由滴滴充电为您提供,请以充电站的实际费用为准。服务公示和须知>",
            "返回","返回","充电价格详情","充电价格详情","滴滴充电")]
        self.assertEqual(self.run_job(phone)["done"],1)
        row, = storage.list_stations(self.db)
        self.assertEqual((row["name"],row["type"],row["provider"],row["totalDisplayed"]),
                         (name,"快充","滴滴充电",None))
        self.assertEqual(row["periods"],[dict(start="00:00", end="24:00", reference=.9,
                                              electricity=.78, service=.12)])
