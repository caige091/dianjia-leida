"""采集和站点库共用的精确匹配规则。保留原始文字用于显示。"""
import unicodedata


# 明确区县后才省略市名，避免把不同城市的同名道路、园区或门店合并。
_NANTONG_DISTRICTS = (
    "崇川区", "通州区", "海门区", "启东市", "如皋市", "海安市", "如东县",
    "港闸区", "海门市", "海安县", "南通经济技术开发区", "南通开发区",
)


def norm_text(value):
    """统一全半角、大小写和空白，保留名称中的数字、符号与方位。"""
    if value is None:
        return ""
    return "".join(unicodedata.normalize("NFKC", str(value)).casefold().split())


def norm_address(value):
    """仅统一南通的省市前缀，区县、街道、楼号等地址细节均参与比较。"""
    text = norm_text(value)
    if text.startswith("江苏省南通市"):
        text = text.removeprefix("江苏省")
    if text.startswith("南通市"):
        district_address = text.removeprefix("南通市")
        if district_address.startswith(_NANTONG_DISTRICTS):
            return district_address
    return text


def address_matches(short, full):
    """允许列表缺少区县前缀，绝不在两个不同区县间做后缀匹配。"""
    a, b = norm_address(short), norm_address(full)
    if not a or not b:
        return False
    if a == b:
        return True
    return (len(a) >= 6 and not a.startswith(_NANTONG_DISTRICTS)
            and any(b == district + a for district in _NANTONG_DISTRICTS))
