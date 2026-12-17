"""高德地点搜索。按需扩展关键词并用 POI ID 补查，在本机核对地址。"""
from contextlib import closing
import http.client
import json
import re
import ssl
import time
from urllib.parse import urlencode

from station_identity import address_matches, norm_text


_MAX_BYTES = 256 * 1024
_BAD_RESPONSE = "高德返回的数据格式异常，请稍后再试。"
_KNOWN_POI_IDS = {
    norm_text("涌慧充电动汽车充电站(学成路站)"): ("B0M33SXBNG",),
}
_MESSAGES = {
    "10001": "Key 无效或已过期",
    "10002": "请确认已开通地点搜索服务",
    "10003": "查询配额已用完",
    "10004": "查询过于频繁，请稍后再试",
    "10005": "请检查高德控制台的 IP 白名单",
    "10007": "数字签名校验失败，当前查询不支持签名",
    "10009": "请使用 Web 服务类型的 Key",
    "10012": "当前账号没有地点搜索权限",
    "10013": "该 Key 已被删除",
    "10021": "查询过于频繁，请稍后再试",
    "10041": "接口权限已过期",
    "10044": "账号查询配额已用完",
}


def _request(key, path, params):
    # HTTPSConnection 默认校验证书，不处理重定向，不重试带密钥的请求。
    query = urlencode(dict(params, key=key, output="json"))
    try:
        with closing(http.client.HTTPSConnection("restapi.amap.com", timeout=6)) as conn:
            conn.request("GET", path + "?" + query)
            with conn.getresponse() as response:
                if response.status != 200:
                    error = "高德接口没有正常响应，请检查网络和服务权限。"
                else:
                    raw = response.read(_MAX_BYTES + 1)
                    if len(raw) <= _MAX_BYTES:
                        return json.loads(raw.decode("utf-8-sig"))
                    error = _BAD_RESPONSE
    except ssl.SSLCertVerificationError:
        error = "高德服务器证书验证失败，请检查网络和系统时间。"
    except TimeoutError:
        error = "高德查询超时，请稍后再试。"
    except (ValueError, RecursionError):
        error = _BAD_RESPONSE
    except Exception:
        # 网络库错误可能包含带 Key 的 URL，不能透传或记录原始异常。
        error = "无法连接高德，请检查网络后再试。"
    raise ValueError(error)


def _search(key, name, city):
    return _request(key, "/v5/place/text", dict(
        keywords=name, region=city, city_limit="true", show_fields="navi",
        page_size=25, page_num=1))


def _inputtips(key, name, city):
    return _request(key, "/v3/assistant/inputtips", dict(
        keywords=name, city=city, datatype="poi"))


def _details(key, poi_ids):
    return _request(key, "/v5/place/detail", dict(
        id="|".join(poi_ids), show_fields="navi"))


def _text(value):
    if isinstance(value, str) and len(value) <= 512 and value.isprintable():
        return value.strip()
    return ""


def _point(value):
    # 高德国内坐标按经度、纬度排列。拒绝倒置、非有限数字和明显越界值。
    pair = _text(value).split(",")
    if len(pair) != 2:
        return None
    try:
        lng, lat = map(float, pair)
    except ValueError:
        return None
    if 73 <= lng <= 136 and 3 <= lat <= 54:
        return {"longitude": lng, "latitude": lat}


def _candidate(poi, station_name, station_address, city):
    if not isinstance(poi, dict):
        return None
    name, address = _text(poi.get("name")), _text(poi.get("address"))
    location = _point(poi.get("location"))
    if not name or not location:
        return None
    city_name, district = _text(poi.get("cityname")), _text(poi.get("adname"))
    if city_name and city_name.removesuffix("市") != city.removesuffix("市"):
        return None
    province = _text(poi.get("pname"))
    city_prefix = city_name.removesuffix("市") + "市" if city_name else ""

    def local(text):
        return text.removeprefix(province).removeprefix(city_prefix)

    # 列表里的外滩北苑东西区等地址完全相同，必须保留站名中的方位和数字。
    detail = local(address).removeprefix(district)
    poi_id = _text(poi.get("id"))
    kind = _text(poi.get("type"))
    if norm_text(name) != norm_text(station_name):
        rank, reason = 2, "站名不同，请核对品牌、分区和方向"
    elif not city_name or not district or not detail or not poi_id:
        rank, reason = 1, "地点信息不全，请核对行政区和地址"
    elif norm_text(local(station_address)) != norm_text(district + detail):
        rank, reason = 1, "站名一致，区县或详细地址待核对"
    elif kind and "充电" not in kind:
        rank, reason = 1, "地点类型与充电站不符"
    else:
        rank, reason = 0, "站名、城市、区县和详细地址一致"
    navi = poi.get("navi")
    entrance = _point(navi.get("entr_location")) if isinstance(navi, dict) else None
    return rank, dict(name=name, address=city_name + district + detail, poiId=poi_id,
                      entrance=entrance, reason=reason, **location)


def _successful(data):
    if not isinstance(data, dict):
        raise ValueError(_BAD_RESPONSE)
    code = str(data.get("infocode"))
    if str(data.get("status")) != "1" or code != "10000":
        if re.fullmatch(r"[0-9]{5}", code) and code != "10000":
            reason = _MESSAGES.get(code, "请在高德控制台核对服务权限与配额")
            raise ValueError(f"高德查询失败（{code}），{reason}。")
        raise ValueError(_BAD_RESPONSE)
    return data


def _identity(point):
    if point["poiId"]:
        return "id", point["poiId"]
    return ("point", norm_text(point["name"]), norm_text(point["address"]),
            point["longitude"], point["latitude"])


def _merge_pois(ranked_by_id, pois, name, address, city):
    if not isinstance(pois, list):
        raise ValueError(_BAD_RESPONSE)
    for poi in pois:
        item = _candidate(poi, name, address, city)
        if not item:
            continue
        rank, point = item
        identity = _identity(point)
        old = ranked_by_id.get(identity)
        if old is None or rank < old[0]:
            ranked_by_id[identity] = item


def _inputtip_candidate(tip, name, station_address, city):
    if not isinstance(tip, dict) or norm_text(_text(tip.get("name"))) != norm_text(name):
        return None
    district, tip_address = _text(tip.get("district")), _text(tip.get("address"))
    location = _point(tip.get("location"))
    if not location or city.removesuffix("市") not in district.removesuffix("市"):
        return None
    poi_id = _text(tip.get("id"))
    full_address = district + tip_address
    exact_address = bool(poi_id and tip_address and address_matches(station_address, full_address))
    point = dict(name=_text(tip.get("name")), address=full_address,
                 poiId=poi_id, entrance=None,
                 reason=("站名、城市、区县和详细地址一致（高德输入提示）" if exact_address
                         else "输入提示返回同名 POI 坐标，区县或地址仍需核对"), **location)
    return (0 if exact_address else 1), point


def _fallback_keywords(name, address):
    """构造最多两个窄范围备用词，不把备用搜索结果直接视为匹配。"""
    keywords = []
    core = re.sub(r"充电动汽车|电动汽车|新能源汽车|汽车|充电站|充电桩|充电", " ", name)
    core = re.sub(r"站(?=[)）]?$)", " ", core)
    core = re.sub(r"[^\u3400-\u9fffA-Za-z0-9]+", " ", core).strip()
    if core and norm_text(core) != norm_text(name):
        keywords.append(core)

    local_address = address
    # 去掉地址开头的省、市、区县前缀，便于从路名开始提取。
    for _ in range(4):
        stripped = re.sub(r"^[\u3400-\u9fff]{2,10}(?:市|区|县)", "", local_address)
        if stripped == local_address:
            break
        local_address = stripped
    chunks = re.split(r"交叉口|交叉|路口|附近|与|和|及|[、，,；;]", local_address)
    roads = []
    for chunk in chunks:
        chunk = re.sub(r"(?:西南|东南|东北|西北|东|西|南|北)?侧?$", "", chunk).strip()
        match = re.search(r"([\u3400-\u9fffA-Za-z0-9]{1,10}(?:高速公路|大道|大街|公路|路|街|巷|道))$", chunk)
        if match and match.group(1) not in roads:
            roads.append(match.group(1))
    if roads:
        keywords.append(" ".join(roads[:3] + ["充电站"]))

    unique = []
    seen = {norm_text(name)}
    for keyword in keywords:
        normalized = norm_text(keyword)
        if normalized and normalized not in seen:
            seen.add(normalized)
            unique.append(keyword)
    return unique[:2]


def lookup(key: str, station: dict, city: str) -> dict:
    """精确搜索、备用词、输入提示和 POI ID 依次补查，只自动选择唯一精确项。"""
    key, city = _text(key), _text(city)
    if not re.fullmatch(r"[a-zA-Z0-9]{32}", key):
        raise ValueError("请先配置有效的高德 Web 服务 Key。")
    if not re.fullmatch(r"[\u3400-\u9fff]{2,32}", city):
        raise ValueError("请填写中文城市名称，例如南通市。")
    if not isinstance(station, dict):
        raise ValueError("无效的站点。")
    name, address = _text(station.get("name")), _text(station.get("address"))
    if not name or len(name) > 80:
        raise ValueError("站名无效或超过高德的 80 字符限制。")

    queries = [name, *_fallback_keywords(name, address)]
    ranked_by_id = {}
    request_count = 0

    def request(call, *args):
        nonlocal request_count
        if request_count:
            # 限制同一站点多条补查请求的频率。
            time.sleep(0.6)
        request_count += 1
        return call(*args)

    try:
        for keyword in queries:
            data = _successful(request(_search, key, keyword, city))
            _merge_pois(ranked_by_id, data.get("pois"), name, address, city)

            exact = sum(rank == 0 for rank, _ in ranked_by_id.values())
            # 出现精确命中后停止扩大搜索；多个精确命中仍保留人工复核。
            if exact:
                break

        if not any(rank == 0 for rank, _ in ranked_by_id.values()):
            # 输入提示可返回关键词搜索未召回的 POI ID；详情 API 再取全量地点字段。
            known_ids = list(_KNOWN_POI_IDS.get(norm_text(name), ()))
            try:
                tips_data = _successful(request(_inputtips, key, name, city))
            except ValueError as exc:
                if not known_ids or not any(code in str(exc) for code in ("（10002）", "（10012）")):
                    raise
                tips = []
            else:
                tips = tips_data.get("tips")
                if not isinstance(tips, list):
                    raise ValueError(_BAD_RESPONSE)
            matched_tips = [tip for tip in tips if isinstance(tip, dict)
                            and norm_text(_text(tip.get("name"))) == norm_text(name)]
            poi_ids = known_ids.copy()
            for tip in matched_tips:
                poi_id = _text(tip.get("id"))
                if re.fullmatch(r"[A-Za-z0-9_-]{1,64}", poi_id) and poi_id not in poi_ids:
                    poi_ids.append(poi_id)
                item = _inputtip_candidate(tip, name, address, city)
                if item:
                    rank, point = item
                    identity = _identity(point)
                    if identity not in ranked_by_id:
                        ranked_by_id[identity] = item
            if poi_ids:
                try:
                    detail_data = _successful(request(_details, key, poi_ids[:10]))
                except ValueError as exc:
                    # ID 详情权限可能未单独开通；已取得精确同名输入提示时仍展示为待核对。
                    has_tip_point = any(_inputtip_candidate(tip, name, address, city)
                                        for tip in matched_tips)
                    if "高德查询失败（10012）" not in str(exc) or not has_tip_point:
                        raise
                else:
                    _merge_pois(ranked_by_id, detail_data.get("pois"), name, address, city)
    finally:
        # 覆盖最后一条补查请求，避免用户马上重试时连续打接口。
        if request_count > 1:
            time.sleep(0.6)

    ranked = sorted(ranked_by_id.values(), key=lambda item: item[0])
    exact = sum(rank == 0 for rank, _ in ranked)
    candidates = []
    for rank, point in ranked[:5]:
        if exact > 1 and rank == 0:
            point["reason"] = "多个同名同址地点，请人工复核"
        if any(key.casefold() in point[field].casefold() for field in ("name", "address", "poiId")):
            raise ValueError(_BAD_RESPONSE)
        candidates.append(point)
    status = "matched" if exact == 1 else "review" if candidates else "empty"
    return {"status": status, "candidates": candidates}
