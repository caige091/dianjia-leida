"""采集任务离线回归。只使用内存中的模拟手机和临时数据库。"""
import json
from datetime import datetime
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from collector import Collector, _Device
import amap_phone_test
from samples.amap_ocr_check import round_hour_boundaries
import storage


def _node(caption, rect, clickable=False):
    x, y, right, bottom = rect
    return ET.Element('node', text=caption, clickable=str(clickable).lower(),
                      bounds=f"[{x},{y}][{right},{bottom}]")


def _page(names, end=False):
    nodes = [_node("搜索框，充电站", (120, 40, 900, 220), True)]
    for i, name in enumerate(names):
        y = 440 + i * 450
        card = _node(name, (0, y, 1080, y + 440), True)
        for j, text in enumerate((name, "文峰街道"+name[-2:], "快充", "空13/62", "0.57", "/度")):
            top = y + 64 * j
            card.append(_node(text, (315, top, 970, top + 60)))
        nodes.extend(card.iter())
    if end:
        nodes.append(_node("没有更多了", (20, 2200, 950, 2300)))
    return nodes


FIRST, SECOND, THIRD = ("汽车充电站(甲)", "汽车充电站(乙)", "汽车充电站(丙)")
HONGQIAO = "星星充电汽车充电站(星星充电-虹桥西村43幢东充电站24小时对外开放)"
SHORT_TITLE = HONGQIAO.removesuffix("外开放)") + "..."
SAMPLE = json.loads((ROOT / "samples/amap-phone-2026-12-15.json")
                    .read_text(encoding="utf8"))["stations"][0]


class FakePhone:
    def __init__(self, pages):
        self.pages = pages
        self.index = 0
        self.taps = []
        self.swipes = 0

    def read(self):
        return self.pages[self.index]

    def swipe(self, nodes):
        self.swipes += 1
        self.index = min(self.index + 1, len(self.pages)-1)
        return self.read()

    def visit(self, device, nodes, name):
        self.taps.append(name)
        return dict(SAMPLE, name=name), self.read()


class ReplayPhone(FakePhone):
    """真实列表、详情、价格页控件的精简版。只有命中预期目标才能进入下一页。"""
    def __init__(self):
        station = SAMPLE["name"]
        detail = [_node(s, (0, 120, 1300, 175)) for s in (
            station, "驾车4.3公里", "10分钟", *SAMPLE["address"], "地图", "电话",
            "电站信息", "快充", "空闲", "12", "/62", "160.0kW|1000V",
            SAMPLE["provider"], "￥", "0.57", "/度", "扫码")]
        detail.extend([_node("24小时价格趋势图", (126, 2130, 469, 2186)),
                       _node("快充价格", (518, 2130, 686, 2186)),
                       _node("￥0.53/度", (346, 2228, 504, 2277)),
                       _node("02:00-06:00", (320, 2532, 528, 2581)),
                       _node("", (0, 0, 1440, 3200))])
        labels = ["快充"]
        for entry in SAMPLE["periods"]:
            labels.append(entry["start"] + "-" + entry["end"])
            for field, heading in [("reference", "参考价"), ("electricity", "电费:"),
                                   ("service", "服务费:")]:
                integer, fraction = f"{entry[field]:.2f}".split(".")
                labels.extend([heading + "￥", integer, "." + fraction, "/度"])
        labels.extend(["返回", "充电价格详情", SAMPLE["provider"]])
        rates = [_node(s, (0, 40, 300, 160)) for s in labels]
        super().__init__([_page([station]), detail, rates])

    def tap(self, x, y):
        if (x, y) != [(642, 470), (424, 2404)][self.index]:
            raise AssertionError("点击目标不正确")
        self.taps.append((x, y))
        self.index += 1

    def wait_page(self, predicate, message):
        nodes = self.read()
        if not predicate([amap_phone_test.label(n) for n in nodes]):
            raise ValueError(message)
        return nodes

    def back(self):
        self.index -= 1

    def clock(self):
        return datetime.fromisoformat(SAMPLE["observedAt"])


class ShortTitleTests(unittest.TestCase):
    def setUp(self):
        # 只替换标题，价格和桩数沿用回放数据。
        self.phone = ReplayPhone()
        self.phone.pages[0] = _page([HONGQIAO])
        self.phone.pages[1][0].set("text", SHORT_TITLE)

    def test_unicode_ellipsis_after_scroll_and_return(self):
        page = self.phone.pages[1]
        self.phone.pages[1] = page[:-5] + page[-1:]
        def scroll(nodes):
            self.phone.swipes += 1
            page[0].set("text", SHORT_TITLE.replace("...", "…").replace("(", "（"))
            self.phone.pages[1] = page
        self.phone.scroll_detail = scroll
        station, restored = amap_phone_test.round_trip(self.phone, self.phone.read(), HONGQIAO)
        self.assertEqual(self.phone.swipes, 1)
        self.assertEqual(station["name"], HONGQIAO)
        self.assertEqual(station["address"], SAMPLE["address"])
        self.assertIs(restored, self.phone.pages[0])

    def test_wrong_station_or_missing_proof_does_not_open_prices(self):
        texts = [amap_phone_test.label(n) for n in self.phone.pages[1]]
        row = amap_phone_test.cards(self.phone.read())[0][0]
        for wrong in (SHORT_TITLE.replace("43", "42"), SHORT_TITLE.replace("东", "西"),
                      SHORT_TITLE.rstrip("."), "星星充电汽车充电站...", "..."):
            with self.subTest(title=wrong):
                self.assertIsNone(amap_phone_test._detail_title(HONGQIAO, [wrong]+texts[1:], row))
        for mismatch in (dict(type="超充"), dict(totalDisplayed=63)):
            with self.subTest(mismatch=mismatch):
                self.assertIsNone(amap_phone_test._detail_title(HONGQIAO, texts, dict(row, **mismatch)))
        self.assertIsNone(amap_phone_test._detail_title(HONGQIAO, texts))
        self.assertIsNone(amap_phone_test._detail_title(HONGQIAO, texts[1:]+[SHORT_TITLE], row))

    def test_ambiguous_prefix_on_same_screen_stops_before_price_tap(self):
        self.phone.pages[0] = _page([HONGQIAO, HONGQIAO.replace("开放)", "开放二期)")])
        with self.assertRaisesRegex(ValueError, "多个站点"):
            amap_phone_test.round_trip(self.phone, self.phone.read(), HONGQIAO)
        self.assertEqual(len(self.phone.taps), 1)

    def test_recover_to_list_on_price_entry_failure(self):
        self.phone.pages[1] = self.phone.pages[1][:-5] + self.phone.pages[1][-1:]
        self.phone.scroll_detail = Mock()
        with self.assertRaisesRegex(ValueError, "已返回列表"):
            amap_phone_test.round_trip(self.phone, self.phone.read(), HONGQIAO)
        self.assertEqual((self.phone.index, len(self.phone.taps)), (0,1))


class ScrollTests(unittest.TestCase):
    def setUp(self):
        self.phone = Mock(target=("-s", "simulated"))
        self.device = _Device(self.phone, Mock(is_set=Mock(return_value=False),
                                               wait=Mock(return_value=False)))

    def frame(self, position):
        page = _page([FIRST], end=True)
        page.append(_node("", (0, 0, 1080, 2400)))
        page[2].set("bounds", f"[315,{position}][970,{position + 60}]")
        return page

    def test_short_slow_scroll_waits_for_title_to_stop(self):
        final = self.frame(440)
        self.phone.read.side_effect = [self.frame(470), self.frame(440), final]
        with patch("collector.adb") as adb:
            self.assertIs(self.device.next_screen(self.frame(490)), final)
            self.assertEqual(adb.call_args.args[-5:], ("496", "1728", "496", "1176", "1200"))
        self.assertEqual(self.phone.read.call_count, 3)

    def test_continuous_motion_prevents_tap(self):
        self.phone.read.side_effect = [self.frame(y) for y in (490,480,470,460)]
        with patch("collector.adb"), self.assertRaisesRegex(ValueError, "未确认.*停稳"):
            self.device.next_screen(self.frame(500))
        self.phone.tap.assert_not_called()

    def test_reveal_title_scrolls_in_reverse(self):
        self.phone.read.return_value = self.frame(500)
        with patch("collector.adb") as adb:
            self.device.reveal_title(self.frame(240))
            self.assertEqual(adb.call_args.args[-5:], ("496", "1056", "496", "1536", "1050"))


class CollectionTests(unittest.TestCase):
    def test_slow_charge_skipped_without_opening(self):
        page = _page([FIRST, SECOND], end=True)
        for n in page:
            if n.get("text") == "快充":
                n.set("text", "慢充")
                break
        self.phone.pages = [page]
        self.job.start(0)
        result = self.wait_until("completed")
        self.assertEqual(self.phone.taps, [SECOND])
        self.assertEqual(result["done"], 1)
        self.assertEqual(self.trip.call_count, 1)

    def setUp(self):
        # 误调用真实 adb 必须直接失败。
        for target in ("amap_phone_test.adb", "collector.adb"):
            self.mock(target, side_effect=AssertionError("禁止对真实手机发送指令"))
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db_path = Path(folder.name)/"stations.db"
        storage.init_db(self.db_path)
        self.phone = FakePhone([_page([FIRST, SECOND]), _page([SECOND, THIRD], end=True)])
        self.mock("collector._Device.next_screen", side_effect=self.phone.swipe)
        self.trip = self.mock("collector.round_trip", side_effect=self.phone.visit)
        self.job = self.make()

    def mock(self, path, **opts):
        p = patch(path, **opts)
        self.addCleanup(p.stop)
        return p.start()

    def make(self):
        job = Collector(self.db_path, phone_factory=lambda: self.phone)
        self.addCleanup(job.shutdown)
        return job

    def wait_until(self, state):
        self.job._thread.join(5)
        result = self.job.status()
        self.assertEqual(result['state'], state, result)
        return result

    def test_scroll_dedup_and_explicit_end(self):
        self.job.start(0)
        result = self.wait_until("completed")
        self.assertEqual(self.phone.taps, [FIRST, SECOND, THIRD])
        self.assertEqual(self.phone.swipes, 1)
        self.assertEqual((result['done'], result['pages'], result['failed']), (3, 2, 0))
        self.assertEqual(len(storage.list_stations(self.db_path)), 3)
        self.assertEqual(result["skipped"],1)
        self.assertEqual(result["logs"][0]["message"], result["message"])

    def test_new_task_skips_saved_and_explicit_refresh_keeps_one_station(self):
        self.phone.pages = [_page([FIRST])]
        self.job.start()
        result = self.wait_until("completed")
        self.assertEqual((result["done"], self.phone.swipes), (1, 2))
        self.job.start(1)
        second = self.wait_until("completed")
        self.assertNotEqual(result["id"], second["id"])
        self.assertEqual((second["skipped"],second["done"],second["failed"]),(1,0,0))
        self.assertEqual(self.phone.taps,[FIRST])
        def update(*args):
            data, page = self.phone.visit(*args)
            return dict(data,observedAt='2026-12-16T09:28:11+08:00'), page
        self.trip.side_effect=update
        self.job.start(1,refresh=True)
        self.assertEqual(self.wait_until("completed")["done"],1)
        self.assertEqual(self.phone.taps, [FIRST, FIRST])
        self.assertEqual(len(storage.list_stations(self.db_path)), 1)
        self.assertEqual(storage.list_stations(self.db_path)[0]["historyCount"],2)

    def test_seed_cards_match_before_click_and_do_not_consume_limit(self):
        payload=json.loads((ROOT/'samples/amap-phone-2026-12-15.json').read_text(encoding='utf8'))
        storage.import_data(self.db_path,payload)
        first,second=[r["name"] for r in payload["stations"]]
        screen=_page([first,second,THIRD],end=True)
        addresses=[n for n in screen if n.get("text")=="文峰街道站)"]
        self.assertEqual(len(addresses),2)
        addresses[0].set('text','文峰街道桃园路南通体育会展中心·地上｜桃园路会展中心')
        addresses[1].set('text','学田街道三里墩路臻如府（建设中）·地上')
        self.phone.pages=[screen]
        self.job.start(1)
        result=self.wait_until("completed")
        self.assertEqual((result["skipped"],result["done"],result["failed"]),(2,1,0))
        self.assertEqual(self.phone.taps,[THIRD])
        self.assertEqual(len(storage.list_stations(self.db_path)),3)
        self.job.shutdown()
        self.job=self.make()
        self.job.start(1)
        result=self.wait_until("completed")
        self.assertEqual((result["skipped"],result["done"]),(3,0))
        self.assertEqual(self.phone.taps,[THIRD])

    def test_unknown_address_never_opens_saved_station(self):
        storage.import_data(self.db_path,{"stations":[SAMPLE]})
        self.phone=ReplayPhone()
        for n in self.phone.pages[0]:
            if n.get('text','').startswith('文峰街道'):
                n.set('text','道路...地址')
        self.phone.pages[0].append(_node('没有更多了',(100,2300,700,2400)))
        self.trip.side_effect=amap_phone_test.round_trip
        self.job.start(1)
        result=self.wait_until("completed")
        self.assertEqual((result["skipped"],result["done"],result["failed"]),(1,0,0))
        self.assertEqual(self.phone.taps,[])
        self.assertEqual(self.phone.index,0)

    def test_duplicate_cards_on_one_screen_open_only_once(self):
        self.phone=ReplayPhone()
        self.phone.pages[0]=_page([SAMPLE["name"],SAMPLE["name"]],end=True)
        self.trip.side_effect=amap_phone_test.round_trip
        self.job.start(0)
        result=self.wait_until("completed")
        self.assertEqual((result["skipped"],result["done"],result["failed"]),(1,1,0))
        self.assertEqual(len(self.phone.taps),2)  # 打开一张站卡和一张价目表

    def test_truncated_detail_keeps_full_name_for_storage_and_deduplication(self):
        self.phone = ReplayPhone()
        self.phone.pages[0] = _page([HONGQIAO], end=True)
        self.phone.pages[1][0].set("text", SHORT_TITLE)
        self.trip.side_effect = amap_phone_test.round_trip
        self.job.start(1)
        self.assertEqual(self.wait_until("completed")["done"], 1)
        station, = storage.list_stations(self.db_path)
        self.assertEqual(station["name"], HONGQIAO)
        self.job.start(0)
        self.assertEqual(self.wait_until("completed")["skipped"], 1)
        self.assertEqual(len(self.phone.taps), 2)

    def test_refresh_setting_persists_on_resume(self):
        self.job.phone_factory=lambda: (_ for _ in ()).throw(ValueError("断开"))
        self.job.start(1,refresh=True)
        self.wait_until("error")
        self.job.shutdown()
        self.job=self.make()
        self.assertTrue(self.job.status()["refresh"])
        self.job.resume()
        self.assertEqual(self.wait_until("completed")["done"],1)

    def test_same_name_other_district_is_skipped_before_click(self):
        storage.import_data(self.db_path,{"stations":[dict(SAMPLE,address="通州区文峰街道桃园路南通体育会展中心")]})
        self.phone=ReplayPhone()
        self.phone.pages[0].append(_node("没有更多了",(100,2300,700,2400)))
        self.trip.side_effect=amap_phone_test.round_trip
        self.job.start(1)
        result=self.wait_until("completed")
        self.assertEqual((result["done"],result["skipped"]),(0,1))
        self.assertEqual(self.phone.taps, [])
        self.assertEqual(len(storage.list_stations(self.db_path)),1)

    def test_kunlun_on_overlapping_screens_and_old_checkpoint(self):
        name = "昆仑网电汽车充电站(中石油南通数字大厦充电站)"
        other = "昆仑网电汽车充电站(中石油南通虹桥路充电站)"
        alternate = name.replace("(", " （").replace(")", "）")
        first, second = _page([FIRST, name]), _page([alternate, other], end=True)
        for n in first + second:
            if n.get("text").startswith("文峰街道"):
                n.set("text", "跃龙南路...数字大厦")
        for n in second[1].iter():
            if n.get("text") == "快充":
                n.set("text", "超充")
            if n.get("text") == "空13/62":
                n.set("text", "空2/20")
        self.phone.pages = [first, second]
        self.job.start(0)
        self.assertEqual(self.wait_until("completed")["done"], 3)
        self.assertEqual(self.phone.taps, [FIRST, name, other])
        # 复现旧版报错断点，已保存的数字大厦站只有依赖位置的旧哈希。
        with self.job._db() as db:
            db.execute("UPDATE job_items SET item='old-position-key' WHERE station_id IN "
                       "(SELECT id FROM stations WHERE name=?)", (name,))
            db.execute("DELETE FROM job_skips")
            db.execute("UPDATE job_runs SET state='error', refresh=1")
        self.phone.taps.clear()
        self.job.resume()
        self.wait_until("completed")
        self.assertEqual(self.phone.taps, [])

    def test_obscured_new_station_scrolls_back_then_uses_fresh_position(self):
        self.phone = ReplayPhone()
        visible = self.phone.pages[0]
        covered = _page([SAMPLE["name"]])
        covered.append(_node("排序", (250, 380, 500, 490)))
        self.phone.pages[0] = covered
        def reveal(nodes):
            self.assertIs(nodes, covered)
            self.assertEqual(self.phone.taps, [])
            self.phone.pages[0] = visible
            return visible
        self.trip.side_effect = amap_phone_test.round_trip
        with patch.object(_Device, "reveal_title", side_effect=reveal) as adjust:
            self.job.start(1)
            self.assertEqual(self.wait_until("completed")["done"], 1)
            adjust.assert_called_once()
        self.assertEqual(self.phone.taps, [(642,470), (424,2404)])

    def test_saved_station_under_header_has_no_tap_or_reverse_swipe(self):
        storage.import_data(self.db_path, {"stations":[SAMPLE]})
        self.phone.pages = [_page([SAMPLE["name"]], end=True)]
        self.phone.pages[0].append(_node("排序", (250, 380, 500, 490)))
        with patch.object(_Device, "reveal_title") as adjust:
            self.job.start(0)
            self.assertEqual(self.wait_until("completed")["skipped"], 1)
            adjust.assert_not_called()
        self.trip.assert_not_called()

    def test_obscured_title_does_not_cause_endless_reverse_swipes(self):
        self.phone = ReplayPhone()
        self.phone.pages[0].append(_node("排序", (250, 380, 500, 490)))
        self.trip.side_effect = amap_phone_test.round_trip
        with patch.object(_Device, "reveal_title", return_value=self.phone.pages[0]) as adjust:
            self.job.start(1)
            self.assertIn("仍被遮挡", self.wait_until("error")["message"])
            adjust.assert_called_once()
        self.assertEqual(self.phone.taps, [])

    def test_removed_station_is_collected_again(self):
        self.job.start(1)
        self.wait_until("completed")
        storage.delete_station(self.db_path,storage.list_stations(self.db_path)[0]["id"])
        self.job.start(1)
        self.assertEqual(self.wait_until("completed")["done"],1)
        self.assertEqual(self.phone.taps,[FIRST,FIRST])

    def test_pause_mid_station_then_relaunch_from_first_page(self):
        entered, proceed = threading.Event(), threading.Event()

        def visit(*args):
            entered.set()
            self.assertTrue(proceed.wait(3))
            return self.phone.visit(*args)

        self.trip.side_effect = visit
        self.job.start(2)
        self.assertTrue(entered.wait(2))
        self.assertEqual(self.job.pause()["state"], "pausing")
        with self.assertRaises(ValueError):
            self.job.start(1)
        proceed.set()
        before = self.wait_until("paused")
        self.assertEqual((self.phone.taps, before["done"]), ([FIRST], 1))
        self.job.shutdown()
        self.job = self.make()
        self.assertEqual(self.job.status()["state"], "paused")
        self.job.resume()
        after = self.wait_until("completed")
        self.assertEqual(self.phone.taps, [FIRST, SECOND])
        self.assertEqual((before["id"], after["done"]), (after["id"], 2))

    def test_restart_does_not_submit_inputs(self):
        self.job.start(1)
        self.wait_until("completed")
        self.job.shutdown()
        db = sqlite3.connect(self.db_path)
        with db:
            db.execute("UPDATE job_runs SET state='running',target=2")
        db.close()
        self.phone.taps.clear()
        self.job = self.make()
        self.assertEqual(self.job.status()["state"], "paused")
        self.assertEqual(self.phone.taps, [])
        self.job.resume()
        self.wait_until("completed")
        self.assertEqual(self.phone.taps, [SECOND])

    def test_error_mid_station_retries_uncommitted_station(self):
        def visit(*args):
            if args[-1] == SECOND:
                raise ValueError("断开连接")
            return self.phone.visit(*args)

        self.trip.side_effect = visit
        self.job.start(2)
        result = self.wait_until("error")
        self.assertEqual((result["done"], result["failed"]), (1, 0))
        self.trip.side_effect = self.phone.visit
        self.job.resume()
        self.wait_until("completed")
        self.assertEqual(self.phone.taps, [FIRST, SECOND])

    def test_invalid_data_recovered_then_advance(self):
        def visit(*args):
            if args[-1] == FIRST:
                raise ValueError("价格不符。已返回列表，未保存异常站点。")
            return self.phone.visit(*args)

        self.trip.side_effect = visit
        self.job.start(2)
        result = self.wait_until("completed")
        self.assertEqual((result["done"], result["failed"]), (1, 1))
        self.assertEqual(self.phone.taps, [SECOND])
        self.assertEqual(len(storage.list_stations(self.db_path)), 1)

    def test_failed_transaction_rolls_back_item_and_observation(self):
        original = storage.save_station

        def fail_after_save(*args, **kwargs):
            original(*args, **kwargs)
            raise sqlite3.OperationalError("模拟磁盘已满")

        with patch.object(storage, "save_station", side_effect=fail_after_save):
            self.job.start(1)
            self.assertEqual(self.wait_until("error")["done"], 0)
        self.assertEqual(storage.list_stations(self.db_path), [])
        self.job.resume()
        self.assertEqual(self.wait_until("completed")["done"], 1)
        self.assertEqual(self.phone.taps, [FIRST, FIRST])

    def test_unauthorized_and_unknown_screen(self):
        def denied():
            raise ValueError("手机未授权")
        self.job.phone_factory = denied
        self.job.start(2)
        self.assertIn("未授权", self.wait_until("error")["message"])
        self.job.phone_factory = lambda: self.phone
        self.phone.pages = [[_node("支付", (12, 36, 45, 65))]]
        self.job.resume()
        self.assertIn("搜索结果", self.wait_until("error")["message"])
        self.assertFalse(self.phone.taps)
        self.assertEqual(self.job.stop()["state"], "stopped")

    def test_modal_does_not_collect_from_behind_prompt(self):
        self.phone.pages[0].append(_node("安全验证", (150, 130, 250, 950)))
        self.job.start(1)
        self.assertIn("页面提示", self.wait_until("error")["message"])
        self.assertEqual(self.phone.taps, [])
        self.assertEqual(self.phone.swipes, 0)

    def test_full_round_trip_and_snapshot_replay(self):
        self.phone = ReplayPhone()
        self.trip.side_effect = amap_phone_test.round_trip
        self.job.start(1)
        self.assertEqual(self.wait_until("completed")["done"], 1)
        self.assertEqual(self.phone.index, 0)
        self.assertEqual(len(self.phone.taps), 2)
        station, = storage.list_stations(self.db_path)
        for key, expected in SAMPLE.items():
            if key == "periods":
                expected = round_hour_boundaries(expected)
            self.assertEqual(station[key], expected, key)

    def test_xpeng_alias_saves_price_page_name_and_returns(self):
        self.phone = ReplayPhone()
        for n in self.phone.pages[1]:
            if n.get("text") == SAMPLE["provider"]:
                n.set("text", "小鹏超级")
        self.phone.pages[2][-1].set("text", "小鹏充电")
        self.trip.side_effect = amap_phone_test.round_trip
        self.job.start(1)
        result = self.wait_until("completed")
        self.assertEqual((result["done"], result["failed"], self.phone.index), (1, 0, 0))
        station, = storage.list_stations(self.db_path)
        self.assertEqual(station["provider"], "小鹏充电")
        self.assertEqual(station["periods"], round_hour_boundaries(SAMPLE["periods"]))

    def test_stop_prevents_next_phone_action(self):
        entered, proceed = threading.Event(), threading.Event()

        def visit(device, *_):
            entered.set()
            self.assertTrue(proceed.wait(3))
            device.tap(50, 50)
            self.fail("不应继续点击")

        self.trip.side_effect = visit
        self.job.start(2)
        self.assertTrue(entered.wait(2))
        self.job.stop()
        proceed.set()
        self.assertEqual(self.wait_until("stopped")["done"], 0)

    def test_illegal_actions(self):
        self.assertEqual(self.job.status()["state"], "idle")
        for action in [self.job.pause, self.job.resume, self.job.stop]:
            with self.assertRaises(ValueError):
                action()
        for limit in [-1, False, "1", 2.1, None]:
            with self.assertRaises(ValueError):
                self.job.start(limit)


if __name__ == "__main__":
    unittest.main()
