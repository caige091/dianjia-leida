"""回放江园23幢、八一路和颐高国际创新中心等站的价格入口布局。"""
import unittest
import tempfile
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from test_collector import ReplayPhone, _node, _page
import amap_phone_test as app
from collector import Collector
from samples.amap_ocr_check import round_hour_boundaries
import storage


NAME = "能效邻里共享汽车充电站(滨江道江园23幢)"
YIGAO = "超翔汽车充电站(南通颐高国际创新中心)"


class ReferencePhone(ReplayPhone):
    def __init__(self, amounts=("￥", "0.85", "/度")):
        super().__init__()
        listing = _page([NAME], end=True)
        for n in listing:
            text = n.get("text")
            n.set("text", {"空13/62": "空1/1", "0.57": "0.85"}.get(text, text))
        detail = [_node(s, (56, 850, 1190, 913)) for s in (
            NAME, "驾车4.7公里", "11分钟", "崇川区北门金航路下地库左拐5米", "地图", "电话",
            "电站信息", "查看历史空闲", "快充", "空闲", "1", "/1", "22.0kW｜1000V")]
        detail.append(_node("充电价格参考", (56, 1940, 358, 2000)))
        for i, part in enumerate(amounts):
            a = 936 + i * 200 // len(amounts)
            b = 936 + (i+1) * 200 // len(amounts)
            detail.append(_node(part, (a, 1908, b, 1960)))
        detail.extend([_node("17:00起涨至￥0.95/度", (731,1980,1139,2025)),
                       _node("查看", (1166,1928,1382,2028), True),
                       _node("立即评价", (42,2527,1398,2666), True),
                       _node("导航", (747,2952,1035,3074)),
                       _node("", (0,0,1440,3200))])
        rates = [_node(t, (80,120,950,250)) for t in (
            "充电价格详情", "能效邻里共享", "快充",
            "00:01-17:00", "参考价￥0.85/度", "电费:￥0.65/度", "服务费:￥0.20/度",
            "17:00-23:59", "参考价￥0.95/度", "电费:￥0.75/度", "服务费:￥0.20/度")]
        self.pages = [listing, detail, rates]

    def tap(self, x, y):
        if self.index == 0:
            return super().tap(x, y)
        if self.index != 1 or not (936 < x < 1136 and 1908 < y < 1960):
            raise AssertionError("未点击当前单价")
        self.taps.append((x, y))
        self.index = 2

    def clock(self):
        return datetime.fromisoformat("2026-12-15T11:30:00+08:00")

    def scroll_detail(self, nodes):
        if self.index != 1 or nodes is not self.pages[1]:
            raise AssertionError("上滑前未使用当前详情页")
        self.swipes += 1


def _yigao_row(amount="1.04", *, separate=True, dy=0):
    """复现高德右侧价格和扫码按钮的控件层级，两层价格容器范围相同。"""
    row = _node("", (44, 1336, 1036, 1413), True)
    row.append(_node("点点畅行充电", (99, 1341, 334, 1407), True))
    actions = _node("", (671, 1336, 1035, 1413), True)
    row.append(actions)
    price = _node("", (671, 1349, 840, 1400), True)
    inner = _node("", (671, 1349, 840, 1400), True)
    price.append(inner)
    inner.extend([_node("¥", (671, 1360, 704, 1400)),
                  _node(amount, (704, 1349, 800, 1400)),
                  _node("/度", (800, 1362, 840, 1399))])
    scan = _node("", (873, 1336, 1035, 1413), True)
    scan.append(_node("扫码", (947, 1350, 1013, 1398)))
    if separate:
        actions.extend([price, scan])
    else:
        actions.extend([*inner, *scan])
    if dy:
        for node in row.iter():
            l, t, r, b = app.bounds(node)
            node.set("bounds", f"[{l},{t+dy}][{r},{b+dy}]")
    return row


class ScanPriceTest(unittest.TestCase):
    def setUp(self):
        self.phone = ReplayPhone()
        listing = _page([YIGAO], end=True)
        for n in listing:
            text = n.get("text")
            n.set("text", {"空13/62": "空4/4", "0.57": "1.04"}.get(text, text))
        self.phone.pages[0] = listing
        self.card = app.cards(listing)[0][0]
        # 分时表为模拟数据，仅用于校验入口和返回流程。
        self.phone.pages[2] = [_node(s, (80, 120, 950, 250)) for s in (
            "充电价格详情", "点点畅行充电", "快充",
            "00:00-24:00", "参考价¥1.04/度", "电费:¥0.84/度", "服务费:¥0.20/度")]

    def detail(self, *rows):
        root = _node("", (0, 0, 1080, 2400))
        root.extend(_node(s, (44, 640, 1036, 776)) for s in (
            YIGAO, "驾车3公里", "8分钟", "崇川区模拟地址", "地图", "电话"))
        root.extend([_node("电站信息", (44, 1078, 209, 1130)),
                     _node("快充", (100, 1191, 166, 1235)),
                     _node("空闲", (191, 1191, 257, 1235)),
                     _node("4", (257, 1185, 287, 1233)),
                     _node("/4", (287, 1192, 319, 1236)),
                     _node("30.0kW|1000V", (92, 1246, 304, 1279))])
        root.extend(rows)
        return list(root.iter("node"))

    def test_tap_only_price_center_and_return_to_list(self):
        self.phone.pages[1] = self.detail(_yigao_row(),
            _node("充电站的指引标识清楚吗?", (305, 1518, 774, 1573)))
        def tap(x, y):
            self.assertEqual((x, y), [(642, 470), (752, 1374)][self.phone.index])
            self.phone.taps.append((x, y))
            self.phone.index += 1
        self.phone.tap = tap
        station, restored = app.round_trip(self.phone, self.phone.read(), YIGAO)
        self.assertEqual(self.phone.taps, [(642, 470), (752, 1374)])
        self.assertEqual(station["detailPrice"], 1.04)
        self.assertEqual(station["periods"][0]["reference"], 1.04)
        self.assertIs(restored, self.phone.pages[0])

    def test_price_target_moves_with_amount_and_row(self):
        station, pt = app._detail_and_entry(self.card, self.detail(_yigao_row("0.89", dy=160)))
        self.assertEqual((station["detailPrice"], pt), (0.89, (752, 1534)))

    def test_unverified_scan_rows_are_not_price_targets(self):
        overlap = _yigao_row()
        overlap[1][1].set("bounds", "[742,1336][1035,1413]")
        inactive = _yigao_row()
        for n in inactive[1][0].iter():
            n.set("clickable", "false")
        for case, rows in (
            ("共享点击区域", [_yigao_row(separate=False)]),
            ("扫码区覆盖金额", [overlap]),
            ("价格块不可点", [inactive]),
            ("推荐站", [_node("相似服务推荐", (44, 1305, 330, 1330)), _yigao_row()]),
            ("评价区", [_node("充电站的指引标识清楚吗?", (305, 1518, 774, 1573)), _yigao_row(dy=300)]),
            ("多个候选", [_yigao_row(), _yigao_row("1.15", dy=135)]),
        ):
            with self.subTest(case=case), self.assertRaises(ValueError):
                app._detail_and_entry(self.card, self.detail(*rows))


class ReferenceTest(unittest.TestCase):
    def test_missing_then_covered_then_visible_trend(self):
        from test_collector import SAMPLE
        phone = ReplayPhone()
        visible = phone.pages[1]
        # 模拟工农南路站的专享价、扫码按钮和上方的补贴活动。
        start = next(i for i,n in enumerate(visible) if app.label(n) == "电站信息")
        visible[start:start] = [_node("高德扫码充电补贴", (44,1145,308,1186)),
                                _node("查看", (937,1145,1003,1186))]
        hidden = visible[:-5] + [_node("高德专享价", (44,1703,195,1744)),
                                 _node("高德扫码充电", (773,1647,1008,1702)), visible[-1]]
        phone.pages[1] = hidden
        covered = visible + [_node("搜周边", (320,2350,550,2470))]
        frames = [hidden, covered, visible]
        def scroll(nodes):
            self.assertIs(nodes, frames[phone.swipes])
            phone.swipes += 1
            phone.pages[1] = frames[phone.swipes]
        phone.scroll_detail = scroll
        station, restored = app.round_trip(phone, phone.read(), SAMPLE["name"])
        self.assertEqual(phone.swipes, 2)
        self.assertEqual(phone.taps, [(642,470), (424,2404)])
        self.assertEqual(station["periods"], round_hour_boundaries(SAMPLE["periods"]))
        self.assertIs(restored, phone.pages[0])

    def test_reference_after_scroll_uses_fresh_bounds_and_original_address(self):
        phone = ReferencePhone()
        visible = phone.pages[1]
        phone.pages[1] = visible[:13] + visible[-1:]
        def scroll(nodes):
            phone.swipes += 1
            phone.pages[1] = [visible[0]] + visible[6:]
        phone.scroll_detail = scroll
        station, _ = app.round_trip(phone, phone.read(), NAME)
        self.assertEqual(phone.swipes, 1)
        self.assertEqual(station["address"], "崇川区北门金航路下地库左拐5米")
        self.assertEqual(phone.taps[-1], (1035,1934))

    def test_reference_below_toolbar_waits_for_safe_position(self):
        phone = ReferencePhone()
        visible = phone.pages[1]
        covered = []
        for n in visible:
            if app.label(n) in ("¥", "0.85", "/度", "查看"):
                l,t,r,b = app.bounds(n)
                n = _node(app.label(n), (l,t+1000,r,b+1000))
            covered.append(n)
        phone.pages[1] = covered
        def scroll(nodes):
            self.assertIs(nodes, covered)
            phone.swipes += 1
            phone.pages[1] = visible
        phone.scroll_detail = scroll
        app.round_trip(phone, phone.read(), NAME)
        self.assertEqual(phone.swipes, 1)
        self.assertEqual(phone.taps[-1], (1035,1934))

    def test_station_change_while_searching_blocks_further_actions(self):
        phone = ReferencePhone()
        visible = phone.pages[1]
        phone.pages[1] = visible[:13] + visible[-1:]
        def scroll(nodes):
            phone.swipes += 1
            phone.pages[1] = [_node("其他充电站", (0,120,1300,175))] + visible[1:]
        phone.scroll_detail = scroll
        with self.assertRaisesRegex(ValueError, "无法确认原站点"):
            app.round_trip(phone, phone.read(), NAME)
        self.assertEqual((phone.swipes, len(phone.taps), phone.index), (1,1,1))

    def test_chart_under_bottom_toolbar_scrolls_before_tapping(self):
        from test_collector import SAMPLE
        phone = ReplayPhone()
        name = SAMPLE["name"]
        # 模拟图片中趋势图被底部“搜周边”工具栏遮住。
        page = phone.pages[1]
        original = [n.get("bounds") for n in page]
        for n in page:
            if app.label(n) in ("24小时价格趋势图", "快充价格", "￥0.53/度", "02:00-06:00"):
                l,t,r,b = app.bounds(n)
                n.set("bounds", f"[{l},{t+800}][{r},{b+800}]")
        page.append(_node("搜周边", (250,2780,600,3060), True))
        def scroll(nodes):
            self.assertIs(nodes, page)
            for n, box in zip(page, original):
                n.set("bounds", box)
            page.pop()
        phone.scroll_detail = scroll
        with self.assertRaises(app.CoveredPrice):
            app.chart_point(page, "快充")
        station, _ = app.round_trip(phone, phone.read(), name)
        self.assertEqual(station["name"], name)
        self.assertEqual(phone.taps[-1], (424,2404))

    def test_trend_title_alone_can_scroll_but_wrong_kind_cannot(self):
        phone = ReplayPhone()
        title = next(n for n in phone.pages[1] if app.label(n) == app.TREND)
        with self.assertRaises(app.CoveredPrice):
            app.chart_point([title], "快充")
        with self.assertRaisesRegex(ValueError, "类型不匹配"):
            app.chart_point(phone.pages[1], "超充")

    def test_search_nearby_never_tapped(self):
        phone = ReferencePhone()
        with self.assertRaisesRegex(ValueError, "其他功能"):
            app.guarded_tap(phone, [_node("搜周边", (0,0,500,500))], 250,250)
        self.assertFalse(phone.taps)

    def test_full_station_saved_once_with_prices_and_zero_idle(self):
        # 复用模拟分时表。卫莱电卡片使用截图的单价和桩数，模拟价格不作为实际报价。
        name = "卫莱电汽车充电站(慧源星城公牛充电桩)"
        phone = ReferencePhone()
        for page in phone.pages:
            for n in page:
                s = n.get("text")
                if s == NAME:
                    n.set("text", name)
                else:
                    n.set("text", s.replace("能效邻里共享", "卫莱电").replace("空1/1", "已满0/1")
                          .replace("0.85", "0.70").replace("0.65", "0.50")
                          .replace("崇川区北门金航路下地库左拐5米", "崇川区慧源星城11栋楼下"))
        phone.pages[1][9:12] = [_node(s, (100,1640,400,1690)) for s in ("已满", "0", "/1")]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "test.db"
            storage.init_db(path)
            task = Collector(path, phone_factory=lambda:phone)
            try:
                for _ in range(2):
                    task.start(0)
                    task._thread.join(5)
                    self.assertEqual(task.status()["state"], "completed", task.status())
                self.assertEqual(task.status()["skipped"], 1)
                self.assertEqual(len(phone.taps), 2)
                self.assertEqual(phone.index, 0)
                station, = storage.list_stations(path)
                self.assertEqual(station["name"], name)
                self.assertEqual((station["idleAtList"], station["idleAtDetail"],
                                  station["totalDisplayed"]), (0,0,1))
                self.assertEqual(station["listPrice"], .70)
                self.assertEqual([r["reference"] for r in station["periods"]], [.70, .95])
            finally:
                task.shutdown()

    def test_idle_changes_between_full_and_available(self):
        for card, detail, expected in [
            ("已满0/1", ["快充", "空闲", "1", "/1"], (0,1)),
            ("空1/1", ["快充已满0/1"], (1,0)),
        ]:
            with self.subTest(card=card):
                phone = ReferencePhone()
                next(n for n in phone.pages[0] if n.get("text") == "空1/1").set("text", card)
                phone.pages[1][8:12] = [_node(s, (100,1640,400,1690)) for s in detail]
                station, _ = app.round_trip(phone, phone.read(), NAME)
                self.assertEqual((station["idleAtList"], station["idleAtDetail"]), expected)

    def test_bayi_uses_price_and_view_even_without_left_caption(self):
        name = "习胜综合能源汽车充电站(南通八一路站)"
        for caption in ("江苏习胜", "充电价格参考", "其他文字", ""):
            for amount, hint in [("0.59", "13:00起涨至¥0.75/度"), ("0.74", "02:00起降至¥0.59/度")]:
                with self.subTest(caption=caption, amount=amount):
                    phone = ReferencePhone()
                    for n in phone.pages[0]:
                        text = n.get("text")
                        n.set("text", {NAME:name, "空1/1":"空8/72", "0.85":amount}.get(text, text))
                    phone.pages[1] = [_node(t, (56, 850, 1190, 913)) for t in (
                        name, "驾车5.2公里", "10分钟", "崇川区星城路和八一路交叉口东南角",
                        "地图", "电话", "电站信息", "查看历史空闲", "快充", "空闲", "8", "/72",
                        "180.0kW|1000V")]
                    phone.pages[1].extend([
                        _node(caption, (154,1954,350,2022)),
                        _node("￥", (926,1928,968,1977)),
                        _node(amount, (968,1897,1089,1978)),
                        _node("/度", (1089,1930,1138,1977)),
                        _node(hint, (769,1988,1110,2037)),
                        _node("查看", (1232,1957,1316,2018)),
                        _node("", (0,0,1440,3200))])
                    for n in phone.pages[2]:
                        n.set("text", n.get("text").replace("能效邻里共享", "江苏习胜")
                              .replace("0.85", amount).replace("0.65", "0.39" if amount == "0.59" else "0.54"))
                    station, restored = app.round_trip(phone, phone.read(), name)
                    self.assertEqual(station["detailPrice"], float(amount))
                    self.assertEqual(phone.taps[-1], (1028,1937))
                    self.assertIs(restored, phone.pages[0])

    def test_missing_left_or_misaligned_view_button_does_not_authorize_price_tap(self):
        for text, box in [("", (1166,1928,1382,2028)), ("查看历史空闲", (1166,1928,1382,2028)),
                          ("查看", (100,1928,320,2028)), ("查看", (1166,2350,1382,2450))]:
            with self.subTest(text=text, box=box):
                phone = ReferencePhone()
                page = phone.pages[1]
                pos = next(i for i, n in enumerate(page) if app.label(n) == "查看")
                page[pos] = _node(text, box)
                with self.assertRaisesRegex(ValueError, "右侧.*已返回列表"):
                    app.round_trip(phone, phone.read(), NAME)
                self.assertEqual(phone.swipes, 3)
                self.assertEqual(len(phone.taps), 1)

    def test_split_next_price_and_recommended_stations_are_not_targets(self):
        phone = ReferencePhone([])
        phone.pages[1][14:14] = [
            _node("13:00起涨至¥", (760,1910,960,1960)),
            _node("0.75", (960,1910,1080,1960)), _node("/度", (1080,1910,1140,1960))]
        phone.pages[1].extend([_node("相似服务推荐", (50,2500,430,2570)),
                               _node("￥0.32/度", (950,2600,1140,2670)),
                               _node("查看", (1200,2600,1300,2670))])
        with self.assertRaisesRegex(ValueError, "唯一可点击"):
            app.round_trip(phone, phone.read(), NAME)
        self.assertEqual(len(phone.taps), 1)

    def test_unsigned_page_rechecked_with_actual_station_rates(self):
        phone = ReferencePhone()
        data = [
            ("00:00-02:00", ".95", ".60", ".35"), ("02:00-07:00", ".55", ".40", ".15"),
            ("07:00-09:00", ".85", ".60", ".25"), ("09:00-11:00", ".95", ".60", ".35"),
            ("11:00-13:00", ".85", ".60", ".25"), ("13:00-17:00", ".85", ".60", ".25"),
            ("17:00-22:00", ".95", ".60", ".35"), ("22:00-23:59", ".85", ".60", ".25"),
        ]
        labels = ["快充"]
        for period, price, power, fee in data:
            labels.extend([period, "参考价¥", "0", price, "/度", "电费: ¥", "0", power, "/度",
                           "|", "服务费: ¥", "0", fee, "/度"])
        labels.extend(["请以充电站的实际费用为准。服务公示和须知>", "返回", "返回",
                       "充电价格详情", "充电价格详情"])
        phone.pages[2] = [_node(t, (60, 200, 1000, 300)) for t in labels]
        station, _ = app.round_trip(phone, phone.read(), NAME)
        self.assertEqual(station["provider"], "未标明")
        self.assertEqual([p["reference"] for p in station["periods"]],
                         [.95, .55, .85, .95, .85, .85, .95, .85])
        self.assertEqual(phone.index, 0)
        phone.index = 2
        station["periods"][1]["reference"] = .56
        with self.assertRaisesRegex(ValueError, "未能复核"):
            app.restore_detail(phone, NAME, station["provider"], station=station)
        self.assertEqual(phone.index, 2)

    def test_full_trip_for_joined_and_split_prices(self):
        for parts in (["￥", "0.85", "/度"], ["¥0.85/度"], ["¥", "0", ".85", "/度"],
                      ["0.85", "元/度"], ["￥0.85", "/度"]):
            with self.subTest(parts=parts):
                phone = ReferencePhone(parts)
                station, restored = app.round_trip(phone, phone.read(), NAME)
                self.assertIs(restored, phone.pages[0])
                self.assertEqual(station["detailPrice"], .85)
                self.assertEqual(station["totalDisplayed"], 1)
                self.assertEqual(station["provider"], "能效邻里共享")
                self.assertEqual(station["periods"][0]["start"], "00:01")
                self.assertEqual(len(phone.taps), 2)

    def test_trend_hint_or_conflicting_prices_are_not_tapped(self):
        for amounts in ([], ["¥0.85/度", "¥0.86/度"], ["17:00起涨至", "¥0.95/度"]):
            phone = ReferencePhone(amounts)
            with self.assertRaisesRegex(ValueError, "唯一可点击.*已返回列表"):
                app.round_trip(phone, phone.read(), NAME)
            self.assertEqual(len(phone.taps), 1)

    def test_overlay_blocks_tap(self):
        phone = ReferencePhone()
        phone.pages[1].append(_node("扫码充电", (900,1900,1150,2000)))
        with self.assertRaisesRegex(ValueError, "点击区域"):
            app.round_trip(phone, phone.read(), NAME)
        self.assertEqual(len(phone.taps), 1)

    def test_delayed_price_entry(self):
        phone = ReferencePhone()
        with patch.object(app, "open_detail", return_value=(app.cards(phone.read())[0][0],
                                                          phone.pages[1][:13])):
            phone.index = 1
            station, _ = app.round_trip(phone, phone.pages[0], NAME)
            self.assertEqual(station["detailPrice"], .85)

    def test_missing_and_multiple_counts_are_distinct(self):
        for extra, reason in [([], "未读到充电类型"), (["快充空1/1", "慢充空闲0/2"], "多组桩数")]:
            phone = ReferencePhone()
            phone.pages[1][8:12] = [_node(s, (56,1650,340,1700)) for s in extra]
            with self.assertRaisesRegex(ValueError, reason):
                app.round_trip(phone, phone.read(), NAME)
            self.assertEqual(len(phone.taps), 1)
