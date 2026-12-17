"""使用本地截图对应的文字验证提取逻辑，无需手机和 OCR 引擎。"""

import json
from pathlib import Path
import unittest

if __package__:
    from .amap_ocr_check import extract, parse_rates
else:
    from amap_ocr_check import extract, parse_rates


LISTING = ["电能侠汽车充电站(南通崇川体育会", "展中心站)优选电站", "快充空16/62"]
DETAIL = [
    "9:03", "电能侠汽车充电站(南通崇川体育会展中心站)",
    "驾车4.3公里11分钟丨崇川区文峰街道桃园路南通体", "育会展中心地图电话",
    "快充空闲16/62", "电能侠充电¥0.57/度扫码",
]
PRICES = [
    "9:03", "充电价格详情电能侠充电", "快充",
    "00:00-02:00参考价¥0.76/度", "电费:¥0.64/度|服务费:¥0.12/度",
    "02:00-06:00最低参考价¥0.53/度", "电费:¥0.37/度|服务费:¥0.16/度",
    "06:00-10:00参考价¥0.57/度", "当前计费时段电费:¥0.57/度|服务费:¥0.00/度",
    "10:00-14:00参考价¥0.57/度", "电费:¥0.37/度|服务费:¥0.20/度",
    "14:00-15:00参考价¥0.76/度", "电费:¥0.64/度|服务费:¥0.12/度",
    "15:00-22:00参考价¥0.86/度", "电费:¥0.86/度|服务费:¥0.00/度",
    "22:00-23:59参考价¥0.76/度", "电费:¥0.64/度服务费:¥0.12/度",
]


class TestRates(unittest.TestCase):
    def test_hour_end_and_next_hour_share_boundary(self):
        rows = ["00:00-06:59参考价¥0.57/度电费:¥0.37/度服务费:¥0.20/度",
                "07:00-23:59参考价¥0.76/度电费:¥0.64/度服务费:¥0.12/度"]
        periods = parse_rates(rows)
        self.assertEqual([(p["start"], p["end"]) for p in periods],
                         [("00:00", "07:00"), ("07:00", "24:00")])
        rows[1] = rows[1].replace("07:00", "06:59")
        self.assertEqual(parse_rates(rows), periods)

    def test_midnight_end_means_next_day(self):
        single = ["00:00-00:00参考价¥0.57/度电费:¥0.37/度服务费:¥0.20/度"]
        self.assertEqual(parse_rates(single)[0]["end"], "24:00")
        rows = [s.replace("23:59", "00:00") for s in PRICES]
        self.assertEqual(parse_rates(rows)[-1]["end"], "24:00")
        with self.assertRaises(ValueError):
            parse_rates(single + single)

    def test_only_first_period_may_start_at_0001(self):
        rows = [line.replace("00:00-", "00:01-") for line in PRICES]
        self.assertEqual(parse_rates(rows)[0]["start"], "00:01")
        with self.assertRaisesRegex(ValueError, "不连续"):
            parse_rates([s.replace("02:00-06", "02:01-06") for s in rows])

    def test_incorrect_sum(self):
        bad = [line.replace("0.53", "0.58") for line in PRICES]
        with self.assertRaisesRegex(ValueError, "之和不符"):
            parse_rates(bad)

    def test_gap_between_periods(self):
        with self.assertRaisesRegex(ValueError, "不连续"):
            parse_rates(PRICES[:5] + PRICES[7:])


class TestStation(unittest.TestCase):
    def test_full_station_is_read(self):
        detail = [s.replace("空闲16/62", "已满0/62") for s in DETAIL]
        station, = extract(LISTING, detail, PRICES)["stations"]
        kind, = station["chargingTypes"]
        self.assertEqual((kind["idleAtCapture"], kind["totalDisplayed"]), (0,62))

    def test_single_type_matches_verified_sample(self):
        path = Path(__file__).with_name("amap-nantong-sports-center.json")
        expected = json.loads(path.read_text(encoding="utf-8"))
        actual = extract(LISTING, DETAIL, PRICES)
        expected["stations"][0]["chargingTypes"][0]["periods"][-1]["end"] = "24:00"
        self.assertEqual(actual["stations"], expected["stations"])

    def test_other_station_same_provider(self):
        with self.assertRaisesRegex(ValueError, "站名"):
            extract(["电能侠汽车充电站(南通崇川三里墩站)"], DETAIL, PRICES)

    def test_price_provider_takes_precedence_over_detail_alias(self):
        detail = DETAIL[:-1] + ["小鹏超级已减¥0.35/度¥0.57/度扫码", "24小时价格趋势图", "¥0.76/度"]
        prices = [line.replace("电能侠充电", "小鹏充电") for line in PRICES]
        station, = extract(LISTING, detail, prices)["stations"]
        self.assertEqual(station["provider"], "小鹏充电")

    def test_invalid_counts(self):
        for count in ("63/62", "0/0"):
            with self.subTest(count=count), self.assertRaisesRegex(ValueError, "空闲数"):
                extract(LISTING, [line.replace("16/62", count) for line in DETAIL], PRICES)

    def test_wrong_current_price(self):
        bad = [line.replace("0.57", "0.76") for line in DETAIL]
        with self.assertRaisesRegex(ValueError, "当前价格"):
            extract(LISTING, bad, PRICES)


if __name__ == "__main__":
    unittest.main()
