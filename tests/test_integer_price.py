"""整数单价的控件回放。创源科技园的入口坐标来自实机，分时表为模拟数据。"""
import unittest
from unittest.mock import Mock

from test_collector import ReplayPhone, _node, _page
from test_reference import _yigao_row
import amap_phone_test as app


NAME = "昆仑网电汽车充电站(中石油南通创源科技园充电站)"


def listing(*price_parts):
    search, card = _page([NAME])[:2]
    card[3].set("text", "空8/10")
    del card[4:]
    # 距离、桩数以外的独立数字和优惠金额都不能当作单价。
    card.append(_node("13", (315, 680, 370, 705)))
    card.append(_node("已减¥2/度", (400, 680, 600, 705)))
    for i, part in enumerate(price_parts):
        card.append(_node(part, (400+i*90, 740, 490+i*90, 790)))
    return [search, *card.iter()]


def header():
    return [_node(s, (44, 640, 1036, 769)) for s in (
        NAME, "驾车4公里", "10分钟", "崇川区模拟地址", "地图", "电话",
        "电站信息", "快充", "空闲", "8", "/10", "240.0kW|1000V")]


class IntegerPriceTests(unittest.TestCase):
    def test_integer_list_price_needs_unit_and_ignores_unrelated_numbers(self):
        for tokens in [("1", "/度"), ("¥", "1", "/度"), ("￥1/度",), ("1元/度",), ("1.0", "/度")]:
            with self.subTest(tokens=tokens):
                (row, _), = app.cards(listing(*tokens))
                self.assertEqual(float(row["listPrice"]), 1)
                self.assertEqual(row["totalDisplayed"], 10)
        with self.assertRaises(ValueError):
            app.cards(listing("1"))

    def test_amount_boundaries_and_forecasts(self):
        self.assertEqual(list(app._unit_prices(["空", "8", "/", "10", "1", "/度"])), [("1", 4, 6)])
        for parts in (["22:00起降至¥", "1", "/度"], ["已减", "¥", "1", "/度"],
                      ["1.", "/度"], ["1.12345", "/度"], ["1", "小时"]):
            with self.subTest(parts=parts):
                self.assertEqual(list(app._unit_prices(parts)), [])

    def test_kunlun_taps_integer_center_without_scrolling(self):
        phone = ReplayPhone()
        phone.pages[0] = listing("1", "/度")
        phone.pages[1] = header() + [
            _node("停车费 该站点停车收费政策以实际为准", (132, 1426, 704, 1470)),
            _node("查看详情", (849, 1426, 981, 1470)),
            _node("昆仑网电", (121, 1631, 278, 1683)),
            _node("¥", (743, 1609, 776, 1649)),
            _node("1", (776, 1585, 804, 1650)),
            _node("/度", (803, 1612, 843, 1649)),
            _node("22:00起降至¥0.78/度", (552, 1657, 822, 1697)),
            _node("查看", (917, 1633, 983, 1681)),
            _node("", (0, 0, 1080, 2400)),
        ]
        phone.pages[2] = [_node(s, (100, 500, 900, 580)) for s in (
            "充电价格详情", "昆仑网电", "快充",
            "00:00-22:00", "参考价¥", "1", "/度", "电费:¥1/度", "服务费:¥0/度",
            "22:00-23:59", "参考价¥0.78/度", "电费:¥0.68/度", "服务费:¥0.10/度")]
        phone.scroll_detail = Mock(side_effect=AssertionError("首屏已显示单价，不应上滑"))

        def tap(x, y):
            self.assertEqual((x, y), [(642, 470), (790, 1617)][phone.index])
            phone.taps.append((x, y))
            phone.index += 1

        phone.tap = tap
        station, restored = app.round_trip(phone, phone.read(), NAME)
        self.assertIs(restored, phone.pages[0])
        phone.scroll_detail.assert_not_called()
        self.assertEqual(phone.taps, [(642, 470), (790, 1617)])
        self.assertEqual((station["listPrice"], station["detailPrice"]), (1, 1))
        self.assertEqual([p["reference"] for p in station["periods"]], [1, .78])
        self.assertEqual(station["periods"][0]["service"], 0)

    def test_integer_price_next_to_scan_requires_independent_button(self):
        row = app.cards(listing("1", "/度"))[0][0]
        for separate in (True, False):
            detail = header() + list(_yigao_row("1", separate=separate).iter())
            detail.append(_node("", (0, 0, 1080, 2400)))
            if separate:
                station, point = app._detail_and_entry(row, detail)
                self.assertEqual((station["detailPrice"], point), (1, (752, 1374)))
            else:
                with self.assertRaises(ValueError):
                    app._detail_and_entry(row, detail)

    def test_integer_trend_label_and_current_price(self):
        phone = ReplayPhone()
        row = app.cards(phone.read())[0][0]
        for n in phone.pages[1]:
            if app.label(n) == "0.57":
                n.set("text", "1")
            elif app.label(n) == "¥0.53/度":
                n.set("text", "¥1/度")
        station, point, _ = app.locate_price_entry(phone, row, phone.pages[1])
        self.assertEqual((station["detailPrice"], point), (1, (424, 2404)))

    def test_integer_rates_still_require_valid_fees_and_totals(self):
        rate, = app.parse_rates(["00:00-00:00", "参考价1/度", "电费:0.97/度", "服务费:0.03/度"])
        self.assertEqual(rate["reference"], 1)
        prefix = ["00:00-24:00", "参考价¥1/度", "电费:¥1/度"]
        for fee in ["", "服务费:¥1/度", "服务费:¥0/度服务费:¥0/度"]:
            with self.subTest(fee=fee), self.assertRaises(ValueError):
                app.parse_rates(prefix + [fee])
