"""离线验证单站的三张截图，按列表、站点、单一充电类型的完整价目表排序。

依赖 rapidocr-onnxruntime 1.4.4。示例
python amap_ocr_check.py list.jpg station.jpg prices.jpg -o sample.json
仅针对样图版式。请确保价格页确实从该站打开，同一运营商可能有多个站。
"""

import argparse
import json
import re
import unicodedata
from decimal import Decimal
from pathlib import Path


PRICE_TITLE = "充电价格详情"
UNSIGNED = "未标明"
# 高德可能将 1.00 显示为 1，也可能把零服务费显示为 0。金额必须带每度单位。
AMOUNT = r"\d+(?:\.\d{1,4})?"
PER_KWH = rf"({AMOUNT})元?/度"
YUAN_PER_KWH = rf"¥{PER_KWH}"
UNIT_PRICE = re.compile(r"¥?" + PER_KWH)
# 列表、站点详情和离线截图共用这一种数量格式。状态、数字和斜杠可能分属不同控件。
SLOT_COUNTS = r"(空(?:\s*闲)?|已\s*满)\s*[:：]?\s*(\d+)\s*[/／]\s*(\d+)"
TYPED_COUNTS = r"(快充|慢充|超充)\s*" + SLOT_COUNTS
DISCOUNT = re.compile(
    rf"(?:\(|【)?(?:已减|立减|已优惠|已省|直降):?¥?{AMOUNT}元?/(?:度|kWh)(?:\)|】)?",
    re.IGNORECASE,
)


def compact(text):
    return re.sub(r"[\s\u200b-\u200f\ufeff]", "", unicodedata.normalize("NFKC", text))


def valid_counts(status, idle, total):
    return 0 <= idle <= total and total > 0 and (compact(status) != "已满" or idle == 0)


def price_provider(labels):
    """以价格页标题署名为准，标题无署名时读取页底的费用提供方。"""
    # 保留独立标签的边界，避免把“小鹏超充”等名称中的“超充”误当作类型按钮。
    parts = [compact(s) for s in labels]
    page = "".join("\n" if s in ("超充", "快充", "慢充", "返回") else s for s in parts)
    require(PRICE_TITLE in page, "未识别到充电价格详情页。")
    for section in page.split(PRICE_TITLE)[1:]:
        header = re.split(r"\n|充电费用由|\d{2}:\d{2}[-–—]", section, maxsplit=1)[0]
        header = re.sub(r"^(?:运营商|服务商|充电运营商):", "", header)
        provider = DISCOUNT.sub("", header).strip(":|>›»〉❯")
        if provider:
            return provider
    footer = re.search(r"充电费用由([^,。\n]{1,60}?)为您提供", page)
    if footer:
        return footer[1]
    # “充电价格参考”有一类价目表仅有费用提示，不推测运营商。
    require("请以充电站的实际费用为准" in page and "参考价" in page, "价格页缺少运营商署名。")
    return UNSIGNED


def require(ok, reason):
    if not ok:
        raise ValueError(f"需要复核，{reason}")


def read_text(engine, path, listing=False):
    blocks, _ = engine(str(path))
    require(blocks, f"{path.name} 未识别到文字")
    # 用坐标重建行，兼容“快充”和“空闲数”被分成两个文字块的情况。
    height = max(point[1] for box, _, _ in blocks for point in box)
    width = max(point[0] for box, _, _ in blocks for point in box)
    rows = []
    for box, text, _ in sorted(blocks, key=lambda item: item[0][0][1]):
        x, y = box[0]
        # 状态栏右侧的网络、电池数字不属于左侧时钟。
        if y < height * 0.04 and x > width * 0.35:
            continue
        # 列表左列照片中的招牌文字会插到两行站名之间。
        if listing and x < width * 0.28:
            continue
        if not rows or y - rows[-1][0] > height * 0.009:
            rows.append((y, []))
        rows[-1][1].append((x, text))
    lines = ["".join(s for _, s in sorted(row)) for _, row in rows]
    return [re.sub(r"\s+", "", unicodedata.normalize("NFKC", line)) for line in lines]


def minutes(time):
    h, m = map(int, time.split(":"))
    require(0 <= h <= 23 and 0 <= m < 60 or time == "24:00", f"时间异常 {time}")
    return 60 * h + m


def round_hour_boundaries(rows):
    """将 :59 边界视为该小时结束，保留价格不同且仅占最后一分钟的时段。"""
    result = []
    for row in rows:
        updated = dict(row)
        for field in ("start", "end"):
            value = updated.get(field)
            if isinstance(value, str) and re.fullmatch(r"(?:[01]\d|2[0-3]):59", value):
                hour = int(value[:2]) + 1
                updated[field] = f"{hour:02d}:00"
        try:
            end = 1440 if updated["end"] == "00:00" else minutes(updated["end"])
            if end <= minutes(updated["start"]) and not (updated["start"] == updated["end"] == "00:00"):
                return [dict(r) for r in rows]
        except (KeyError, TypeError, ValueError):
            return [dict(r) for r in rows]
        result.append(updated)
    return result


def parse_rates(lines):
    data = "".join(lines)
    spans = list(re.finditer(r"(\d{2}:\d{2})[-–—](\d{2}:\d{2})", data))
    require(spans, "没有时段")
    periods = []
    # 部分价目表从 00:01 标价。保留实际起点，零点这一分钟不补价。
    previous = "00:01" if spans[0][1] == "00:01" else "00:00"
    for i, span in enumerate(spans):
        start, end = span.groups()
        # 高德用 00:00 表示次日零点。单段 00:00–00:00 即全天。
        if i == len(spans) - 1 and end == "00:00":
            end = "24:00"
        # 有些页面把上一段终点写成 06:59，下一段从 07:00 开始。
        adjacent_hour = previous.endswith(":59") and minutes(start) == minutes(previous) + 1
        require((start == previous or adjacent_hour) and minutes(end) > minutes(start), f"{start} 附近时段不连续")
        row = data[span.end():spans[i + 1].start() if i + 1 < len(spans) else None]
        amounts = []
        for label in ("参考价", "电费", "服务费"):
            matches = re.findall(label + r":?" + UNIT_PRICE.pattern, row)
            require(len(matches) == 1, f"{start} 的{label}缺失或重复")
            amounts.append(Decimal(matches[0]))
        total, electricity, service = amounts
        require(total == electricity + service, f"{start} 的电费与服务费之和不符")
        periods.append(dict(start=start, end=end, reference=float(total),
                            electricity=float(electricity), service=float(service)))
        previous = end
    require(previous in ("23:59", "24:00"), "末尾时段可能需要下滑")
    return round_hour_boundaries(periods)


def extract(listing, detail, prices):
    station = "\n".join(detail)
    names = [s for s in detail if "充电站" in s and s.endswith(")")]
    require(len(names) == 1, "没有唯一的站名")
    name = names[0]
    require(name in "".join(listing), "列表未匹配站名")
    address = re.search(r"驾车[^\n]*?分钟[丨|](.*?)地图(?=电话)", "".join(detail))
    require(address and not re.search(r"\.{2,}|…", address[1]), "地址缺失或被截断")
    counts = list(re.finditer(TYPED_COUNTS, station))
    require(len(counts) == 1, "此样例要求单一充电类型")
    kind, status, idle, total = counts[0].groups()
    require(valid_counts(status, int(idle), int(total)), "空闲数或总数异常")
    provider = price_provider(prices)
    require([s for s in prices if s in ("超充", "快充", "慢充")] == [kind], "价格类型不明确")
    periods = parse_rates(prices)
    now = detail[0]
    require(re.fullmatch(r"\d{1,2}:\d{2}", now) and now == prices[0], "截图时间不一致")
    # 详情页只取趋势图之前的单价，跳过运营商品牌别名和减免小字。
    body = compact(station[counts[0].end():]).split("24小时价格趋势图", 1)[0]
    current = re.findall(YUAN_PER_KWH, DISCOUNT.sub("", body))
    active = [r for r in periods if minutes(r["start"]) <= minutes(now) < minutes(r["end"])]
    require(len(current) == 1 and len(active) == 1 and float(current[0]) == active[0]["reference"],
            "详情页当前价格与时段参考价不一致")
    return {
        "sourceName": "高德地图", "sourceType": "用户提供的三张截图", "sampleOnly": True,
        "screenshotTime": now, "screenshotDate": None, "timeZone": "Asia/Shanghai",
        "priceUnit": "元/度", "note": "保留页面显示的时段终点和参考价。价格页按截图顺序关联，运营商取自价格页，已核对类型和当前价。数量为页面所示，未核实物理桩数。",
        "stations": [{"name": name, "address": address[1], "provider": provider,
                      "chargingTypes": [{"type": kind, "totalDisplayed": int(total),
                                         "idleAtCapture": int(idle), "periods": periods}]}],
    }


if __name__ == "__main__":
    from rapidocr_onnxruntime import RapidOCR
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("screenshots", nargs=3, type=Path)
    parser.add_argument("-o", "--output", type=Path)
    args = parser.parse_args()
    engine = RapidOCR(intra_op_num_threads=3, inter_op_num_threads=1)
    result = extract(*(read_text(engine, path, listing=i == 0)
                       for i, path in enumerate(args.screenshots)))
    output = json.dumps(result, indent=2, ensure_ascii=False)
    if args.output:
        args.output.write_text(output + "\n", encoding="utf-8")
    else:
        print(output)
