"""回放高德控件，验证运营商识别、价格、返回和错误提示。"""
import unittest
from unittest.mock import patch

from test_collector import ReplayPhone, _page, _node
import amap_phone_test as app


NAME = "星星充电汽车充电站(星星充电崇川区城南新村充电站对外)"
FOOTER = "充电费用由星星充电为您提供，请以充电站的实际费用为准。"
ROWS = [
    ("00:00-02:00", "0.68", "0.53"), ("02:00-06:00", "0.59", "0.44"),
    ("06:00-07:00", "0.68", "0.53"), ("07:00-11:00", "0.78", "0.63"),
    ("11:00-13:00", "0.59", "0.44"), ("13:00-22:00", "0.78", "0.63"),
    ("22:00-23:59", "0.68", "0.53"),
]


def nodes(strings):
    return [_node(s, (20, 50, 100, 110)) for s in strings]


class StarPhone(ReplayPhone):
    def __init__(self):
        super().__init__()
        screen = _page([NAME], end=True)
        for n in screen:
            s = n.get("text")
            n.set("text", {"快充":"超充", "空13/62":"空9/12", "0.57":"0.78"}.get(s,s))
        detail = nodes([NAME, "驾车2公里", "8分钟", "崇川区新城桥街道跃东巷城南新村",
                        "地图", "电话", "电站信息", "超充", "空闲", "9", "/12",
                        "600.0kW｜1000V", "￥", "0.78", "/度", "高德专享价", "高德扫码充电"])
        detail.extend(self.pages[1][-5:])
        detail[-4].set("text", "超充价格")
        detail[-3].set("text", "￥0.59/度")
        price = ["超充"]
        for period, total, electricity in ROWS:
            price.extend([period, "参考价￥", total, "/度", "电费: ￥", electricity, "/度",
                          "|", "服务费: ￥", "0.15", "/度"])
        self.pages = [screen, detail, nodes(price + [FOOTER, "返回", "返回",
                                                    "充电价格详情", "充电价格详情", "星星充电"])]

    def clock(self):
        return app.datetime(2026,12,15,10,12)


def discount_phone(parts, signature="浩瀚能源"):
    # 复用七段模拟价目表，只替换本次要核对的名称和优惠控件。
    phone = StarPhone()
    name = "浩瀚能源汽车充电站(测试站)"
    for n in phone.pages[0] + phone.pages[1]:
        if n.get("text") == NAME:
            n.set("text", name)
    phone.pages[1][12:12] = nodes(parts)
    for n in phone.pages[2]:
        n.set("text", n.get("text").replace("星星充电", signature))
    return phone, name


class TestProvider(unittest.TestCase):
    def test_discount_is_neither_provider_nor_price(self):
        for parts in (["浩瀚能源已减¥0.35/度"],
                      ["浩瀚能源", "已减￥0.35/度"],
                      ["浩瀚", "能源", "已减", "￥", "0.35", "/度"],
                      ["浩瀚能源", "已", "减¥", "0", ".08", "/", "度"],
                      ["浩瀚能源 （已优惠 0.2 元／度）"],
                      ["浩瀚能源", "立减：￥ 1.00 / 度"]):
            with self.subTest(parts=parts):
                phone, name = discount_phone(parts)
                station, restored = app.round_trip(phone, phone.read(), name)
                self.assertIs(restored, phone.pages[0])
                self.assertEqual(station["provider"], "浩瀚能源")
                self.assertEqual(station["detailPrice"], .78)
                self.assertEqual(station["periods"][3]["reference"], .78)

    def test_detail_alias_with_discount_does_not_override_price_provider(self):
        for brand in ("浩瀚能源科技", "浩瀚能源2号", "其他运营商"):
            with self.subTest(brand=brand):
                phone, name = discount_phone([brand, "已减¥0.35/度"])
                station, restored = app.round_trip(phone, phone.read(), name)
                self.assertEqual(station["provider"], "浩瀚能源")
                self.assertIs(restored, phone.pages[0])

    def test_two_unlabelled_prices_are_still_ambiguous(self):
        phone, name = discount_phone(["浩瀚能源", "¥", "0.35", "/度"])
        with self.assertRaisesRegex(ValueError, "唯一的详情单价"):
            app.round_trip(phone, phone.read(), name)

    def test_discount_amount_on_card_is_not_a_second_list_price(self):
        phone, name = discount_phone(["浩瀚能源"])
        card = phone.pages[0][1]
        for i, text in enumerate(["已减", "¥", "0.35", "/度"]):
            card.append(_node(text, (315 + i*80, 638, 390 + i*80, 670)))
        row, _ = app.cards(phone.read())[0]
        self.assertEqual((row["name"], row["listPrice"]), (name, "0.78"))

    def test_no_provider_between_power_and_price(self):
        phone = StarPhone()
        station, restored = app.round_trip(phone, phone.read(), NAME)
        self.assertIs(restored, phone.pages[0])
        self.assertEqual(station["provider"], "星星充电")
        self.assertEqual(station["powerLabel"], "600.0kW|1000V")
        self.assertEqual(station["totalDisplayed"], 12)
        self.assertEqual(station["type"], "超充")
        self.assertEqual(len(station["periods"]), 7)
        self.assertTrue(all(r["service"] == .15 for r in station["periods"]))

    def test_unbranded_station_without_detail_provider(self):
        phone, old_name = discount_phone([], "小鹏充电")
        name = "汽车充电站(测试站)"
        for n in phone.pages[0] + phone.pages[1]:
            if n.get("text") == old_name:
                n.set("text", name)
        station, restored = app.round_trip(phone, phone.read(), name)
        self.assertEqual(station["provider"], "小鹏充电")
        self.assertIs(restored, phone.pages[0])

    def test_read_and_return_use_same_checks(self):
        for labels in (["充电价格详情星星充电"], ["充电价格", "详情", "星星","充电"],
                       ["充电价格详情", "星 星 充 电\u200b"],
                       ["充电价格详情", "充电价格详情", "星星充电"],
                       ["充电价格详情"]):
            with self.subTest(labels=labels):
                p=StarPhone()
                p.pages[1][12:12] = nodes(["星星", "充电", ">"])
                p.pages[2][-3:]=nodes(labels)
                station, restored=app.round_trip(p,p.read(),NAME)
                self.assertEqual(p.index,0)
                self.assertIs(restored,p.pages[0])
                self.assertEqual(station["provider"],"星星充电")
                self.assertEqual([r["reference"] for r in station["periods"]],
                                 [.68,.59,.68,.78,.59,.78,.68])

    def test_header_then_footer_and_brand_with_type_word(self):
        for labels, expected in [
            (["充电价格详情", "小鹏", "充电", "超充", FOOTER], "小鹏充电"),
            (["充电价格详情", "小鹏超充", "超充"], "小鹏超充"),
            (["充电价格详情", "超充", "充电费用由小鹏", "充电为您提供"], "小鹏充电"),
        ]:
            with self.subTest(labels=labels):
                self.assertEqual(app.price_provider(labels), expected)

    def test_unrelated_text_cannot_authorize_back(self):
        phone = StarPhone()
        phone.pages[2][-6:] = nodes(["充电价格详情", "超充", "其他站推荐星星充电"])
        with self.assertRaisesRegex(ValueError, "缺少运营商"):
            app.round_trip(phone, phone.read(), NAME)
        self.assertEqual(phone.index, 2)

    def test_price_page_change_still_blocks_back(self):
        phone = StarPhone()
        phone.index = 2
        with self.assertRaisesRegex(ValueError, "运营商发生变化"):
            app.restore_list(phone, NAME, "小鹏充电")
        self.assertEqual(phone.index, 2)

    def test_read_error_is_not_masked_by_return_error(self):
        p=StarPhone()
        with patch.object(app,"read_prices",side_effect=ValueError("测试原始错误")), \
                patch.object(app,"restore_list",side_effect=ValueError("测试返回失败")):
            with self.assertRaisesRegex(ValueError,"测试原始错误.*测试返回失败"):
                app.round_trip(p,p.read(),NAME)
