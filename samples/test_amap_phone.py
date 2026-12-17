"""使用模拟的高德列表控件验证选取逻辑，不连接设备。"""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import amap_phone_test as phone


def node(text, box, tap=False):
    return ET.Element("node", text=text, bounds=box, clickable=str(tap).lower(),
                      package=phone.APP)


def listing(idle=16, address="文峰街道桃园路南通体育会展中心"):
    return [
        node("搜索框，充电站", "[127,100][786,232]", True),
        node("电能侠汽车充电站(南通崇川体育会展中心站)", "[0,372][1080,901]", True),
        node('<font size="32">电能侠汽车充电站(南通崇川体育会</font>', "[324,405][999,467]"),
        node(address, "[324,534][875,578]"),
        node("快充", "[325,649][392,688]"),
        node(f"空{idle}/62", "[392,649][508,688]"),
        node("0.57", "[418,823][492,866]"),
        node("/度", "[493,823][540,867]"),
        node("扫码", "[941,1847][997,1887]", True),
    ]


class PhoneTest(unittest.TestCase):
    def test_unknown_screen_and_provider_never_trigger_back(self):
        for labels in (["订单"], ["充电价格详情", "其他运营商"]):
            mocked = Mock()
            mocked.read.return_value = [node(t, "[0,0][20,20]") for t in labels]
            with self.assertRaises(ValueError):
                phone.restore_list(mocked, "测试充电站", "电能侠充电")
            mocked.back.assert_not_called()

    def test_dynamic_chart_and_overlay(self):
        nodes = [node("24小时价格趋势图", "[126,2130][469,2186]"),
                 node("快充价格", "[518,2130][686,2186]"),
                 node("￥0.53/度", "[346,2228][504,2277]"),
                 node("02:00-06:00", "[320,2532][528,2581]"),
                 node("", "[0,0][1440,3200]")]
        point = phone.chart_point(nodes, "快充")
        self.assertEqual(point, (424, 2404))
        mocked = Mock()
        nodes.append(node("扫码", "[320,2300][528,2460]", True))
        with self.assertRaisesRegex(ValueError, "点击"):
            phone.guarded_tap(mocked, nodes, *point)
        mocked.tap.assert_not_called()

    def test_separate_count_power_and_fragmented_address(self):
        (row, _), = phone.cards(listing())
        texts = [row["name"], "营业时间", "驾车4.3公里", "10分钟",
                 *"崇川区文峰街道桃园路南通体育会展中心", "地图", "电话",
                 "电站信息", "查看历史空闲", "快充", "空闲", "12", "/62",
                 "160.0kW|1000V", "电能侠充电", "￥", "0.57", "/度", "扫码",
                 "24小时价格趋势图", "快充价格"]
        nodes = [node(t, "[10,10][50,50]") for t in texts]
        detail = phone.read_detail(row, nodes)
        self.assertEqual(detail["address"], "崇川区文峰街道桃园路南通体育会展中心")
        self.assertEqual((detail["idleAtDetail"], detail["idleAtList"], detail["totalDisplayed"]),
                         (12, 16, 62))
        self.assertEqual(detail["powerLabel"], "160.0kW|1000V")
        with self.assertRaisesRegex(ValueError, "桩数"):
            phone.read_detail(dict(row, totalDisplayed=63), nodes)

    def test_one_screen_split_prices(self):
        tokens = ["快充", "00:00-23:59", "参考价￥", "0", ".57", "/度", "当前计费时段",
                  "电费: ¥", "0", ".37", "/度", "|", "服务费: ¥", "0", ".20", "/度",
                  "返回", "充电价格详情", "电能侠充电"]
        nodes = [node(t, "[20,25][50,65]") for t in tokens]
        station = dict(provider="电能侠充电", type="快充", detailPrice=.57)
        now = phone.datetime(2026, 12, 15, 9, 27)
        self.assertEqual(phone.read_prices(station, nodes, now)[0]["service"], .2)
        with self.assertRaisesRegex(ValueError, "当前时段"):
            phone.read_prices(dict(station, detailPrice=.76), nodes, now)
        alias = dict(station, provider="其他")
        phone.read_prices(alias, nodes, now)
        self.assertEqual(alias["provider"], "电能侠充电")

    def test_title_not_the_scan_button(self):
        data = listing()
        (row, title), = phone.cards(data)
        self.assertIs(title, data[2])
        self.assertEqual(row["name"], data[1].get("text"))
        self.assertEqual((row["idle"], row["totalDisplayed"], row["listPrice"]), (16, 62, "0.57"))

    def test_repeat_updates_without_duplicate(self):
        result = phone.merge_cards([phone.cards(listing()), phone.cards(listing(15))])
        self.assertEqual([s["idle"] for s in result], [15])

    def test_merge_same_names_at_different_locations(self):
        result = phone.merge_cards([phone.cards(listing()), phone.cards(listing(address="学田街道另一处"))])
        self.assertEqual(len(result), 1)

    def test_incomplete_card_and_impossible_counts(self):
        for data in (listing()[:-2], listing(63), listing()[1:]):
            with self.assertRaises(ValueError):
                phone.cards(data)

    def test_full_cards_joined_split_and_spaced(self):
        for tokens, total in [(["快充", "已满0/1"], 1), (["慢充已满0/8"], 8),
                              (["超充", "已满 0／12"], 12), (["快充", "已", "满", "0", "/", "20"], 20)]:
            with self.subTest(tokens=tokens):
                data = listing()
                data[4:6] = [node(t, f"[{320+i*65},649][{382+i*65},688]")
                             for i,t in enumerate(tokens)]
                (row, _), = phone.cards(data)
                self.assertEqual(row["idle"], 0)
                self.assertEqual(row["type"], tokens[0][:2])
                self.assertEqual(row["totalDisplayed"], total)

    def test_invalid_full_counts_are_not_guessed(self):
        for label in ("已满0/0", "已满1/2", "已满", "已满0/"):
            data = listing()
            data[5].set("text", label)
            with self.assertRaises(ValueError):
                phone.cards(data)

    def test_no_tap_if_focus_changes(self):
        with patch.object(phone, "adb", side_effect=["List of devices attached\nsample\tdevice\n",
                                                     "mCurrentFocus=Window{other.app/activity}"]) as adb:
            with self.assertRaisesRegex(ValueError, "前台"):
                phone.Phone().tap(401, 425)
            self.assertFalse(any("input" in call.args for call in adb.call_args_list))

    def test_ambiguous_target(self):
        with patch.object(phone, "adb", return_value="List of devices attached\na\tdevice\nb\tdevice\n"):
            with self.assertRaisesRegex(ValueError, "一台"):
                phone.Phone()


if __name__ == "__main__":
    unittest.main()
