"""模拟高德地点搜索。所有 HTTPS 连接均由测试替身接管。"""
import json
import ssl
import traceback
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import amap_lookup


KEY = "FakeKey1" * 4
CITY = "南通市"
STATION = dict(id=19, name="星星充电站（外滩北苑西区）",
               address="崇川区任港街道外滩北苑", detailPrice=0.89)
WEST = dict(id="B0TESTWEST", name="星星充电站(外滩北苑西区)",
            pname="江苏省", cityname=CITY, adname="崇川区", address="任港街道外滩北苑",
            location="120.836612,32.004311", type="汽车服务;充电站;充电站",
            navi={"entr_location": "120.836600,32.004300", "navi_poiid": "B0TESTENTRY"})
EAST = dict(WEST, name="星星充电站(外滩北苑东区)", id="B0TESTEAST",
            location="120.837518,32.004685", navi=[])


class LookupTest(unittest.TestCase):
    def setUp(self):
        client = patch("amap_lookup.http.client.HTTPSConnection")
        self.https = client.start()
        self.addCleanup(client.stop)
        self.conn = self.https.return_value
        self.response = self.conn.getresponse.return_value.__enter__.return_value
        self.response.status = 200

    def query(self, *pois, **station):
        self.response.read.return_value = json.dumps(
            dict(status="1", infocode="10000", pois=pois), ensure_ascii=False).encode()
        return amap_lookup.lookup(KEY, dict(STATION, **station), CITY)

    def test_unique_match_beats_wrong_direction_and_only_sends_name_and_city(self):
        result = self.query(EAST, WEST)
        self.assertEqual(result["status"], "matched")
        best, other = result["candidates"]
        self.assertEqual(best["name"], WEST["name"])
        self.assertEqual(best["address"], CITY + STATION["address"])
        self.assertEqual(best["poiId"], WEST["id"])
        self.assertEqual((best["longitude"], best["latitude"]), (120.836612, 32.004311))
        self.assertEqual(best["entrance"], {"longitude": 120.8366, "latitude": 32.0043})
        self.assertIsNone(other["entrance"])
        self.assertNotIn(KEY, repr(result))
        self.https.assert_called_once_with("restapi.amap.com", timeout=6)
        self.conn.request.assert_called_once()
        method, target = self.conn.request.call_args.args
        url = urlsplit(target)
        self.assertEqual((method, url.path), ("GET", "/v5/place/text"))
        self.assertEqual(parse_qs(url.query), dict(
            key=[KEY], region=[CITY], keywords=[STATION["name"]], city_limit=["true"],
            show_fields=["navi"], page_size=["25"], page_num=["1"], output=["json"]))
        self.conn.close.assert_called_once()

    def test_empty_or_other_city_is_never_selected(self):
        empty = dict(status="empty", candidates=[])
        self.assertEqual(self.query(), empty)
        self.assertEqual(self.query(dict(WEST, cityname="北京市")), empty)
        self.assertEqual(self.query(dict(WEST, adname="通州区"),
                                    address="北京市通州区任港街道外滩北苑")["status"], "review")

    def test_incomplete_or_conflicting_information_requires_review(self):
        for poi in (EAST, dict(WEST, address=[]), dict(WEST, address="任港街道外滩北苑东区"),
                    dict(WEST, id=""), dict(WEST, cityname=""), dict(WEST, adname=""),
                    dict(WEST, adname="通州区"), dict(WEST, type="购物服务;商场")):
            with self.subTest(poi=poi):
                result = self.query(poi)
                self.assertEqual(result["status"], "review")
                self.assertTrue(result["candidates"][0]["reason"])
        self.assertEqual(self.query(WEST, address="任港街道外滩北苑")["status"], "review")
        self.assertEqual(self.query(dict(WEST, address=STATION["address"]),
                                    address="江苏省南通市" + STATION["address"])["status"], "matched")

    def test_ambiguity_checked_before_limiting_display(self):
        result = self.query(WEST, *[EAST] * 6, dict(WEST, id="B0TESTOTHER"))
        self.assertEqual(result["status"], "review")
        self.assertEqual(len(result["candidates"]), 5)
        for poi in result["candidates"][:2]:
            self.assertIn("多个", poi["reason"])

    def test_invalid_or_swapped_coordinates_never_become_locations(self):
        for bad in ("32.004311,120.836612", "120,nan", "inf,32", "0,0", "120,32,11",
                    None, [], "120°E,32°N"):
            with self.subTest(value=bad):
                self.assertEqual(self.query(dict(WEST, location=bad))["status"], "empty")
                poi = self.query(dict(WEST, navi={"entr_location": bad}))["candidates"][0]
                self.assertIsNone(poi["entrance"])

    def assert_safe_error(self, pattern):
        with self.assertRaisesRegex(ValueError, pattern) as raised:
            amap_lookup.lookup(KEY, STATION, CITY)
        self.assertIsNone(raised.exception.__context__)
        self.assertIsNone(raised.exception.__cause__)
        failure = "".join(traceback.format_exception(raised.exception))
        for secret in (KEY, "/v5/place/text?", "RAW_RESPONSE"):
            self.assertNotIn(secret, failure)

    def test_error_metadata_and_echoed_secrets_never_leave_module(self):
        for code in ("10001", "10003", "10005", "10009", "10012", "10021", "10044", "19999", KEY):
            self.response.read.return_value = json.dumps(dict(
                status="0", infocode=code, info="RAW_RESPONSE" + KEY)).encode()
            self.assert_safe_error(code if code != KEY else "格式异常")
        for field in ("name", "id", "address"):
            self.response.read.return_value = json.dumps(dict(
                status=1, infocode=10000, pois=[dict(WEST, **{field: KEY})])).encode()
            self.assert_safe_error("格式异常")

    def test_malformed_truncated_or_oversized_responses(self):
        for raw in (b"RAW_RESPONSE", b"[]", b'{"status":1,"infocode":10000,"pois":{}}',
                    b'{"status":1,"infocode":10000,"pois":[]}' + b" " * amap_lookup._MAX_BYTES):
            self.response.read.return_value = raw
            self.assert_safe_error("格式异常")
        self.response.read.assert_called_with(amap_lookup._MAX_BYTES + 1)

    def test_redirect_does_not_replay_key(self):
        self.response.status = 302
        self.assert_safe_error("响应")
        self.conn.request.assert_called_once()
        self.response.read.assert_not_called()

    def test_connection_errors_are_sanitized_without_retry(self):
        for exc, pattern in ((TimeoutError, "超时"), (ssl.SSLCertVerificationError, "证书"),
                             (OSError, "网络"), (RuntimeError, "网络")):
            self.conn.request.reset_mock()
            self.conn.request.side_effect = exc("/v5/place/text?key=" + KEY)
            self.assert_safe_error(pattern)
            self.conn.request.assert_called_once()

    def test_invalid_input_is_rejected_before_network_access(self):
        for key, item, city in (("", STATION, CITY), (KEY, STATION, ""), (KEY, STATION, "A&B"),
                                (KEY, None, CITY), (KEY, {}, CITY), (KEY, {"name": "字" * 81}, CITY)):
            with self.assertRaises(ValueError):
                amap_lookup.lookup(key, item, city)
        self.https.assert_not_called()


if __name__ == "__main__":
    unittest.main()
