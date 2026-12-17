"""高德真机小样测试。默认只读取前台充电站卡片，不保留原始屏幕或控件树。"""
import argparse
from datetime import datetime
from decimal import Decimal
import html
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import unicodedata
from xml.etree import ElementTree as ET

from samples.amap_ocr_check import (
    DISCOUNT, PRICE_TITLE, SLOT_COUNTS, UNIT_PRICE, UNSIGNED, YUAN_PER_KWH,
    compact, minutes, parse_rates, price_provider, valid_counts,
)
from station_identity import norm_text

APP = "com.autonavi.minimap"
SDK = Path(os.getenv("ANDROID_HOME") or os.getenv("ANDROID_SDK_ROOT") or r"D:\AndroidStudioSDK")
ADB = os.getenv("CHARGE_ADB") or shutil.which("adb") or str(SDK / "platform-tools" / "adb.exe")
TREE_DUMP = ("exec-out", "uiautomator", "dump", "/dev/tty")
TREE_RETRY_DELAYS = (.7, 1.5)
KINDS = ("快充", "慢充", "超充")
UNLABELED = "未标注"


class TreeReadError(RuntimeError):
    """只重试当前屏幕的读取。不能让站点解析的 ValueError 处理逻辑触发返回。"""


def _tree_nodes(raw):
    start = raw.find("<hierarchy")
    end = raw.find("</hierarchy>", start)
    if start < 0:
        if "could not get idle state" in raw.lower():
            raise TreeReadError("等待页面稳定超时")
        if "null root" in raw.lower():
            raise TreeReadError("手机暂未提供页面根节点")
        raise TreeReadError("手机未返回控件树" if raw.strip() else "手机返回空内容")
    if end < 0:
        raise TreeReadError("控件树传输不完整")
    try:
        root = ET.fromstring(raw[start:end + len("</hierarchy>")])
    except ET.ParseError as exc:
        raise TreeReadError("控件树格式不完整") from exc
    if root.find("node") is None:
        raise TreeReadError("控件树中没有节点")
    check(root.get("rotation") == "0", "请保持手机竖屏。")
    nodes = [n for n in root.iter("node") if n.get("package") == APP]
    check(nodes, "无法确认高德界面。")
    return nodes


def check(ok, message):
    if not ok:
        raise ValueError(message)


def adb(*args):
    result = subprocess.run([ADB, *args], capture_output=True, timeout=18,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    msg = (result.stdout + result.stderr).decode("utf-8", errors="replace")
    check("INJECT_EVENTS" not in msg, "手机拒绝模拟输入，已停止。请检查 USB 调试（安全设置）。")
    if args[-len(TREE_DUMP):] == TREE_DUMP and "SecurityException" not in msg:
        # 部分手机把 uiautomator 的临时失败原因写入 stderr，退出码仍可能是 0。
        if result.returncode == 0 or re.search(r"could not get idle state|null root", msg, re.I):
            return msg
    check(result.returncode == 0 and "SecurityException" not in msg, "ADB 操作失败，请检查连接和授权。")
    return result.stdout.decode("utf-8", errors="replace")


def bounds(node):
    numbers = tuple(map(int, re.findall(r"-?\d+", node.get("bounds", ""))))
    check(len(numbers) == 4, "控件没有有效坐标。")
    return numbers


def label(node):
    raw = node.get("text") or node.get("content-desc") or ""
    return unicodedata.normalize("NFKC", re.sub("<[^>]*>", "", html.unescape(raw))).strip()


def unique(items, message):
    check(len(items) == 1, message)
    return items[0]


class Phone:
    on_tree_retry = None

    def __init__(self):
        devices = [s.split() for s in adb("devices").splitlines()[1:] if s.strip()]
        device = unique(devices, "需要恰好一台已授权的手机。")
        check(not os.getenv("ANDROID_SERIAL") or device[0] == os.environ["ANDROID_SERIAL"],
              "手机已更换，停止本次测试。")
        check(device[1:] != ["unauthorized"], "请在手机上确认允许这台电脑进行 USB 调试。")
        check(device[1:] == ["device"], "手机未授权或离线。")
        self.target = ("-s", device[0])

    def foreground(self):
        info = adb(*self.target, "shell", "dumpsys", "window")
        check(any("mCurrentFocus=" in s and APP + "/" in s for s in info.splitlines()),
              "高德地图没有处于前台，已停止。")
        check("mDreamingLockscreen=true" not in info, "请先解锁手机。")

    def read(self):
        for attempt in range(len(TREE_RETRY_DELAYS) + 1):
            self.foreground()
            try:
                raw = adb(*self.target, *TREE_DUMP)
            except subprocess.TimeoutExpired:
                self.foreground()
                reason = "读取控件树超时"
            else:
                self.foreground()
                try:
                    return _tree_nodes(raw)
                except TreeReadError as exc:
                    reason = str(exc)
            if attempt == len(TREE_RETRY_DELAYS):
                raise TreeReadError(f"连续 {attempt+1} 次读不到控件树，最后一次为{reason}。"
                                    "已保留进度，请恢复高德充电站列表后继续采集。")
            delay = TREE_RETRY_DELAYS[attempt]
            if self.on_tree_retry:
                self.on_tree_retry(f"{reason}，正在重读当前页面（{attempt+1}/{len(TREE_RETRY_DELAYS)}）。", delay)
            else:
                time.sleep(delay)

    def tap(self, x, y):
        self.foreground()
        adb(*self.target, "shell", "input", "tap", str(x), str(y))
        time.sleep(1.3)

    def back(self):
        self.foreground()
        adb(*self.target, "shell", "input", "keyevent", "KEYCODE_BACK")
        time.sleep(1)

    def scroll_detail(self, nodes):
        width = max(bounds(n)[2] for n in nodes)
        height = max(bounds(n)[3] for n in nodes)
        check(height > width, "请保持手机竖屏。")
        self.foreground()
        x = str(int(width * .46))
        adb(*self.target, "shell", "input", "swipe", x, str(int(height * .65)),
            x, str(int(height * .49)), "900")
        time.sleep(1.3)

    def clock(self):
        ts = adb(*self.target, "shell", "date", "+%FT%T%z").strip()
        return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%S%z")

    def wait_page(self, predicate, message):
        for attempt in range(3):
            nodes = self.read()
            if predicate([label(n) for n in nodes if label(n)]):
                return nodes
            if attempt < 2:
                time.sleep(.7)
        raise ValueError(message)


def is_list(labels):
    return any("搜索框" in s and "充电站" in s for s in labels)


def _unit_prices(labels):
    """匹配完整单价，返回金额及对应控件范围。桩数、距离等孤立数字不算单价。"""
    for start, text in enumerate(labels):
        if not text or not (text.startswith("¥") or text[0].isdigit()):
            continue
        # 不从货币符号或小数点后重新起读，也不把调价预告、减免当成当前单价。
        if start and (labels[start-1] == "¥" or re.search(
                r"(?:\d\.|^\.|(?:\d{1,2}:\d{2}起?|[涨降]至|已减|立减|已优惠|已省|直降):?¥?)$",
                labels[start-1])):
            continue
        value = ""
        for end, token in enumerate(labels[start:start+10], start+1):
            if not re.fullmatch(r"[¥0-9./度元]+", token):
                break
            # 如总桩数 10 紧邻单价 1，不能拼成 101。允许分开的 1、.04、/度。
            if value and value[-1].isdigit() and token[0].isdigit():
                break
            value += token
            match = UNIT_PRICE.fullmatch(value)
            if match:
                yield match[1], start, end
                break


def cards(nodes):
    check(is_list(map(label, nodes)), "请打开高德充电站列表。")
    result = []
    width = max(bounds(n)[2] for n in nodes)
    for n in nodes:
        name = label(n)
        if n.get("clickable") != "true" or "充电站" not in name or "搜索框" in name:
            continue
        x, y, right, bottom = bounds(n)
        if right - x < .6 * width or bottom - y < .16 * width:
            continue
        descendants = n.findall(".//node")
        children = [c for c in (descendants or nodes) if c is not n and label(c)
                    and y <= bounds(c)[1] < bounds(c)[3] <= bottom and bounds(c)[0] > right * .26]
        children.sort(key=lambda c: (bounds(c)[1] // 15, bounds(c)[0]))
        labels = [label(c) for c in children]
        markers = [s for s in labels if s in KINDS]
        # 保留控件边界，避免把总数和后面的价格拼在一起。兼容“快充已满0/1”单控件。
        slots = re.findall(r"(?<!\S)(快充|慢充|超充)?" + SLOT_COUNTS + r"(?=\s|$)", " ".join(labels))
        if len(slots) > 1:
            continue
        idle = total = None
        if slots:
            kind, status, free, count = slots[0]
            if kind:
                markers.append(kind)
            idle, total = int(free), int(count)
            if not valid_counts(status, idle, total):
                continue
        elif any(re.match(r"^(?:快充|慢充|超充)?(?:已满|空闲|空(?:\d|$))", compact(s)) for s in labels):
            # 不把残缺的空闲数或已满标志当成无标签卡片。
            continue
        price_labels = [compact(s) for s in _without_discounts(labels)]
        prices = [amount for amount, _, _ in _unit_prices(price_labels)]
        titles = [c for c in children if len(label(c)) >= 5 and name.startswith(label(c))]
        if len(markers) > 1 or len(prices) != 1 or not titles:
            continue
        address = next((s for s in labels if ("街道" in s or "镇" in s)
                        and "充电站" not in s and not s.startswith("停车费")), None)
        if address and ("..." in address or "…" in address):
            address = None
        card = dict(name=name, listAddress=address, type=markers[0] if markers else None, idle=idle,
                    totalDisplayed=total, listPrice=prices[0])
        result.append((card, titles[0]))
    check(result, "未找到包含可点击站名和唯一单价的完整站点卡片。")
    return result


def merge_cards(pages):
    """不同屏幕、地址和充电类型的同名卡片只保留一份。"""
    found = {}
    for page in pages:
        for row, _ in page:
            found[norm_text(row["name"])] = row
    return list(found.values())


class CoveredTitle(ValueError):
    """列表顶部固定控件可能覆盖仍存在于控件树中的站名。"""


class SlowCharge(ValueError):
    """列表无标记，打开本站后才明确是慢充。"""


def list_top(nodes):
    # 搜索栏下方还有筛选栏，有些版本只提供搜索栏的无障碍文字。
    width = max(bounds(n)[2] for n in nodes)
    top = int(width * .35)
    for n in nodes:
        text = label(n)
        if ("搜索框" in text or text in {"附近", "排序", "筛选", "高德扫码优惠"}
                or re.fullmatch(r"附近\d+公里", text)):
            bottom = bounds(n)[3]
            if bottom <= width * .8:
                top = max(top, bottom)
    return top + int(width * .01)


def guarded_tap(phone, nodes, x, y):
    for n in nodes:
        left, top, right, bottom = bounds(n)
        if left <= x < right and top <= y < bottom:
            check(not re.search("搜周边|扫码|支付|订单|导航|打车|立即充电|领取|电话|路线|授权", label(n)),
                  "点击区域存在其他功能，已停止。")
    phone.tap(x, y)


TREND = "24小时价格趋势图"


def _section_start(texts):
    # 没有桩信息的详情页可能只在地址下方显示单价。
    return texts.index("电站信息") if "电站信息" in texts else texts.index("地图")


def _station_section(texts):
    """只检查本站的电站信息，排除下方推荐站和评价。"""
    section = []
    for text in texts[_section_start(texts)+1:]:
        s = compact(text)
        if s == "评价" or s.startswith(("相似服务推荐", "附近充电站", "充电站指引标识", "充电站的指引标识", "立即评价", "评价(")):
            break
        section.append(text)
    return section


def _counts(info):
    # “/62”和“160.0kW”是相邻控件，拼接时必须保留边界。
    return list(dict.fromkeys(re.findall(r"(?<!\S)(?:(快充|慢充|超充)\s*)?" + SLOT_COUNTS +
                                        r"(?=\s|$)", " ".join(info))))


def _type_compatible(left, right):
    return left == right or {left, right} <= {"快充", "超充"}


def _resolve_kind(previous, markers):
    kinds = {s for s in markers if s in KINDS}
    if "慢充" in kinds or previous == "慢充":
        raise SlowCharge("已确认该站为慢充。")
    check(len(kinds) <= 1, "该站有多种充电类型，暂只采集单一类型。")
    # 高德会在不同页面把同一站标成快充或超充。用户确认按快充归类。
    if previous in {"快充", "超充"} and kinds and previous not in kinds and kinds <= {"快充", "超充"}:
        return "快充"
    if previous in KINDS:
        check(not kinds or previous in kinds, "充电类型不匹配。")
        return previous
    return next(iter(kinds), UNLABELED)


def _detail_title(name, texts, station=None):
    """返回页面实际显示的标题。仅明确省略的标题可用前缀、桩型及总数核对。"""
    if is_list(texts) or PRICE_TITLE in compact("".join(texts)):
        return None
    if "电站信息" not in texts:
        if "地图" not in texts or name not in texts[:texts.index("地图")]:
            return None
        header = texts[texts.index(name):texts.index("地图")]
        section = [compact(s) for s in _station_section(texts)]
        if any(s.startswith("驾车") for s in header) and (TREND in section or
                (("查看" in section or "扫码" in section) and any(_unit_prices(section)))):
            return name
        return None
    head = texts[:texts.index("电站信息")]
    if name in head:
        return name
    if not station:
        return None
    full = norm_text(name)
    for title in head:
        shown = norm_text(title)
        if not shown.endswith("..."):
            continue
        prefix = shown.rstrip(".")
        # 拒绝只显示品牌或泛称的短标题，以及任何中间省略、数字或方位差异。
        if (len(prefix) < 8 or not full.startswith(prefix) or len(prefix) >= len(full)
                or ("(" in full and not prefix.partition("(")[2])):
            continue
        section = _station_section(texts)
        end = next((i for i, s in enumerate(section) if compact(s) == TREND), len(section))
        counts = _counts(section[:end])
        if len(counts) == 1:
            kind, status, idle, total = counts[0]
            if (kind and _type_compatible(kind,station["type"]) and
                    int(total) == station["totalDisplayed"]
                    and valid_counts(status, int(idle), int(total))):
                return title
    return None


def open_detail(phone, nodes, name):
    listing = cards(nodes)
    matches = [(r, t) for r, t in listing if r["name"] == name]
    check(matches, "指定站点不在可见列表内。")
    check(all(r["type"] != "慢充" for r, _ in matches), "已跳过慢充站。")
    top_edge = list_top(nodes)
    visible = [(r, t) for r, t in matches if bounds(t)[1] >= top_edge
               and r["type"] == matches[0][0]["type"]]
    if not visible:
        raise CoveredTitle("站名被顶部栏遮挡，未点击。")
    row, title = visible[0]
    left, top, right, bottom = bounds(title)
    guarded_tap(phone, nodes, (left + right) // 2, (top + bottom) // 2)
    detail = phone.wait_page(lambda s: _detail_title(name, s, row) is not None,
                             "无法确认目标站详情页。")
    shown = _detail_title(name, [label(n) for n in detail if label(n)], row)
    if shown != name:
        prefix = norm_text(shown).rstrip(".")
        check(not any(norm_text(r["name"]) != norm_text(name) and norm_text(r["name"]).startswith(prefix)
                      and r["type"] in (None, row["type"]) and r["totalDisplayed"] in (None, row["totalDisplayed"])
                      for r, _ in listing), "多个站点的省略站名、桩型及总数相同，无法确认目标站。")
    return row, detail


def _without_discounts(labels):
    """优惠小字可能跨控件，匹配后按原边界拆回，避免把实际价格与桩数等文字合并。"""
    parts = [compact(s) for s in labels]
    masked, count = DISCOUNT.subn(lambda m: " " * len(m[0]), "".join(parts))
    if not count:
        return labels
    result = []
    offset = 0
    for original, part in zip(labels, parts):
        remaining = masked[offset:offset + len(part)]
        offset += len(part)
        if remaining.strip():
            result.append(original if remaining == part else remaining.replace(" ", ""))
    return result


class PriceEntryMissing(ValueError):
    """详情页价格区域可能仍在加载。"""


def _separate_price_blocks(items, nodes, width):
    """仅认可与“扫码”并列、范围互不重叠的独立单价控件。"""
    scans = {n for s, n in items if s == "扫码"}
    if not scans:
        return {}
    parents = {child: parent for parent in nodes for child in parent}
    blocks = {}
    for scan in scans:
        button = scan
        while button in parents:
            row = parents[button]
            # 沿扫码文字向上找仅包含“扫码”的按钮，不把整行当按钮。
            if compact("".join(label(n) for n in button.iter())) != "扫码":
                break
            if button.get("clickable") == "true":
                bx, bt, br, bb = bounds(button)
                for block in row:
                    if block is button or block.get("clickable") != "true":
                        continue
                    left, top, right, bottom = bounds(block)
                    if not (0 <= left < right <= bx < br <= width and bx-right <= width*.23
                            and bt <= (top+bottom)//2 < bb and 0 <= top < bottom):
                        continue
                    parts = [n for n in block.iter() if label(n)]
                    value = compact("".join(label(n) for n in parts))
                    if UNIT_PRICE.fullmatch(value):
                        blocks[tuple(parts)] = (left, top, right, bottom)
            button = row
    return blocks


def _reference_entry(items, width, nodes=()):
    """识别右侧有“查看”的单价，或与扫码按钮独立的价格块。只点金额。"""
    buttons = [bounds(n) for s, n in items if s == "查看"]
    blocks = _separate_price_blocks(items, nodes, width)
    candidates = {}
    for amount, i, end in _unit_prices([s for s, _ in items]):
        parts = items[i:end]
        boxes = [bounds(n) for s, n in parts if re.search(r"\d", s)]
        left, right = min(b[0] for b in boxes), max(b[2] for b in boxes)
        top, bottom = max(b[1] for b in boxes), min(b[3] for b in boxes)
        x, y = (left + right) // 2, (top + bottom) // 2
        # 有调价预告时金额会略高于按钮。根据实际屏宽允许对齐误差。
        if not (0 <= left < right <= width and right-left < width * .45 and 0 <= top < bottom):
            continue
        view = any(0 <= bx-right <= width * .23 and bx < br and bt < bb
                   and -width * .065 <= y - (bt+bb)//2 <= width * .015
                   for bx, bt, br, bb in buttons)
        block = blocks.get(tuple(n for _, n in parts))
        if view or (block and block[0] <= left < right <= block[2] and block[1] <= y < block[3]):
            candidates.setdefault((float(amount), (x, y)), i)
    if not candidates:
        raise PriceEntryMissing("未找到唯一可点击的当前单价，请核对右侧“查看”或独立的价格区域。")
    (price, point), index = unique(list(candidates.items()), "未找到唯一可点击的当前单价，存在多个候选。")
    return price, point, index


def _detail_address(title, texts):
    head = texts[texts.index(title):_section_start(texts)+1]
    check("地图" in head, "详情页没有地址标记。")
    address = "".join(head[:head.index("地图")])
    match = re.search(r"驾车.*?(?:\d+分钟|\d+小时)(.+)$", address)
    check(match and len(match[1]) > 4 and "..." not in match[1] and "…" not in match[1],
          "无法读取完整地址。")
    return match[1]


def _detail_and_entry(row, nodes, *, address=None):
    labeled = [(s, n) for n in nodes if (s := label(n))]
    texts = [s for s, _ in labeled]
    title = _detail_title(row["name"], texts, row)
    check(title is not None, "未确认目标站的电站信息。")
    if address is None:
        address = _detail_address(title, texts)
    start = _section_start(texts)
    section = [(compact(s), labeled[start+1+i][1]) for i, s in enumerate(_station_section(texts))]
    entry = next((i for i, (s, _) in enumerate(section) if s == TREND), None)
    point = None
    if entry is None:
        price, point, entry = _reference_entry(section, max(bounds(n)[2] for n in nodes), nodes)
    info = _without_discounts(texts[start:start+1+entry])
    counts = _counts(info)
    markers = [compact(s) for s in info if compact(s) in KINDS]
    if point is None:
        markers.extend(s[:-2] for s, _ in section[entry+1:] if s.endswith("价格") and s[:-2] in KINDS)
    idle, total = None, row["totalDisplayed"]
    if counts:
        marker, status, free, count = unique(counts, "电站信息里有多组桩数，暂只采集单一类型。")
        markers.append(marker)
        idle, total = int(free), int(count)
        check(valid_counts(status, idle, total) and row["totalDisplayed"] in (None, total),
              "桩数或类型不匹配。")
    else:
        totals = re.findall(r"(?<!\S)(快充|超充|慢充)?\s*(?:共|总计|总数:?)\s*(\d+)\s*(?:个|台|把|根|桩|枪)(?=\s|$)",
                            " ".join(info))
        if totals:
            marker, count = unique(totals, "电站信息里有多组桩数，暂只采集单一类型。")
            markers.append(marker)
            check(int(count) > 0 and total in (None, int(count)), "桩数不匹配。")
            total = int(count)
        elif row["type"] and total is not None and not markers:
            raise ValueError("未读到充电类型和空闲数/总数。")
    kind = _resolve_kind(row["type"], markers)
    if point is None:
        prices = re.findall(YUAN_PER_KWH, compact("".join(info)))
        if not prices:
            prices = [v for v, _, _ in _unit_prices([compact(s) for s in info])]
        price = unique(prices, "未读到唯一的详情单价。")
    power = next((s for s in info if "kW" in s), None)
    return dict(name=row["name"], address=address, type=kind,
                totalDisplayed=total, idleAtDetail=idle, idleAtList=row["idle"],
                powerLabel=power, detailPrice=float(price), listPrice=float(row["listPrice"])), point


def read_detail(row, nodes):
    return _detail_and_entry(row, nodes)[0]


class CoveredPrice(ValueError):
    """价格图存在，但可用的柱子位于悬浮栏或屏幕边缘。"""


def chart_point(nodes, kind):
    titles = [n for n in nodes if compact(label(n)) == TREND]
    if not titles:
        raise CoveredPrice("价格图尚未进入可见区域。")
    title = unique(titles, "无法定位趋势图。")
    types = {label(n) for n in nodes if label(n) in ("快充价格", "超充价格", "慢充价格")}
    if not types and kind != UNLABELED:
        raise CoveredPrice("趋势图标题已出现，价格类型尚不可见。")
    observed = {s[:-2] for s in types}
    check(not observed or observed == {kind} or observed <= {"快充","超充"},
          "趋势图充电类型不匹配。")
    y0 = bounds(title)[3]
    width = max(bounds(n)[2] for n in nodes)
    height = max(bounds(n)[3] for n in nodes)
    toolbar = [bounds(n) for n in nodes if compact(label(n)) in ("搜周边", "导航", "路线", "打车")]
    points = []
    # 选择同一柱的价签和时段之间的中点，不依赖分辨率或价格值。
    for n in nodes:
        if not re.fullmatch(r"\d\d:\d\d[-–]\d\d:\d\d|当前时段", label(n)):
            continue
        a, y, b, _ = bounds(n)
        middle = (a + b) // 2
        if not .12 * width < middle < .72 * width:
            continue
        for m in nodes:
            l, t, r, v = bounds(m)
            if (UNIT_PRICE.fullmatch(compact(label(m))) and y0 < t < y
                    and abs(middle - (l+r)/2) < width * .035
                    and width * .06 < y-v < width * .4):
                cy = (v+y)//2
                # 高德底部浮动工具栏可能覆盖控件树中仍可见的价格柱。
                if (cy < height * .86 and cy > height * .10 and
                        not any(l <= middle < r and t-width*.02 <= cy < b+width*.02
                                for l, t, r, b in toolbar)):
                    points.append((middle, cy))
    if points:
        return min(points, key=lambda p: abs(p[1] - height * .50))
    raise CoveredPrice("价格柱被底部工具栏遮挡或尚未进入可点击区域。")


def read_prices(station, nodes, now):
    texts = [compact(label(n)) for n in nodes if label(n)]
    # 详情页可能显示站点简称，运营商只取自本次打开的价格页。
    station["provider"] = price_provider(texts)
    station["type"] = _resolve_kind(station["type"], texts)
    periods = parse_rates(texts)
    minute = now.hour * 60 + now.minute
    active = unique([p for p in periods if minutes(p["start"]) <= minute < minutes(p["end"])
                     or minute == 1439 and p["end"] == "23:59"], "当前时段无法确定。")
    check(Decimal(str(active["reference"])) == Decimal(str(station["detailPrice"])),
          "当前时段与详情页价格不符，请重新核对。")
    return periods


def restore_detail(phone, name, provider=None, *, station=None):
    """只从确认过的价目表退回原站，不处理未知弹窗。"""
    labels = [label(n) for n in phone.read() if label(n)]
    if PRICE_TITLE in compact("".join(labels)):
        # 仅比较本次价格页前后两次的署名，防止读取期间切到了其他价格页。
        current = price_provider(labels)
        check(provider and current.casefold() == provider.casefold(),
              "读取期间价格页运营商发生变化，停止返回。")
        if current == UNSIGNED:
            texts = list(map(compact, labels))
            same = station and station.get("_priceText") == "".join(texts)
            if station and station.get("periods"):
                if not station.get("_priceText"):
                    same = [s for s in texts if s in KINDS] == [station["type"]]
                same = same and parse_rates(texts) == station["periods"]
            check(same,
                  "无署名价目表的类型或分时价格未能复核，停止返回。")
        phone.back()
        detail = phone.wait_page(lambda s: _detail_title(name, s, station) is not None,
                                 "未返回同一座充电站，已停止。")
        labels = [label(n) for n in detail if label(n)]
    check(_detail_title(name, labels, station) is not None,
          "无法确认原站点，停止返回。")


def restore_list(phone, name, provider=None, *, station=None):
    restore_detail(phone, name, provider, station=station)
    phone.back()
    restored = phone.wait_page(is_list, "未返回搜索结果，已停止。")
    check(any(r["name"] == name for r, _ in cards(restored)), "列表位置变化，需复核。")
    return restored


def locate_price_entry(phone, row, detail):
    """首屏确认地址，之后每次只用新读到的本站控件决定点击位置。"""
    address = None
    scrolls = 0
    reread = False
    while True:
        try:
            station, point = _detail_and_entry(row, detail, address=address)
            if point is None:
                point = chart_point(detail, station["type"])
            elif point[1] >= max(bounds(n)[3] for n in detail) * .86:
                raise CoveredPrice("当前单价位于底部工具栏区域。")
            return station, point, detail
        except (PriceEntryMissing, CoveredPrice) as exc:
            if not scrolls and not reread and isinstance(exc, PriceEntryMissing):
                # 等待异步加载，已出现的入口不用滑动。
                reread = True
                detail = phone.read()
                continue
            if scrolls == 3:
                raise ValueError(f"已上滑 3 次，仍未定位到安全的分时价格入口。{exc}") from exc
            if address is None:
                texts = [label(n) for n in detail if label(n)]
                address = _detail_address(_detail_title(row["name"], texts, row), texts)
            phone.scroll_detail(detail)
            scrolls += 1
            detail = phone.read()


def round_trip(phone, nodes, name, *, test_recovery=False):
    row, detail = open_detail(phone, nodes, name)
    try:
        station, point, detail = locate_price_entry(phone, row, detail)
    except ValueError as exc:
        try:
            restore_list(phone, name, station=row)
        except ValueError as back_error:
            raise ValueError(f"{exc} 返回核对也失败。{back_error}") from exc
        if isinstance(exc, SlowCharge):
            raise
        raise ValueError(f"{exc} 已返回列表，未保存异常站点。") from exc
    guarded_tap(phone, detail, *point)
    rates = phone.wait_page(lambda s: PRICE_TITLE in compact("".join(s)) and "参考价" in "".join(s),
                            "未进入充电价格详情。")
    now = phone.clock()
    # 即使时段格式无法解析，也能复核同一页后返回列表，继续处理其他站。
    station["_priceText"] = compact("".join(label(n) for n in rates if label(n)))
    if test_recovery:
        # 先验证原始数据完整，再仅从电脑内存副本去掉第一项服务费标签。
        read_prices(station, rates, now)
        missing = next((n for n in rates if "服务费" in label(n)), None)
        check(missing is not None, "缺少测试所需的服务费控件。")
        rates = [n for n in rates if n is not missing]
    try:
        station["periods"] = read_prices(station, rates, now)
    except ValueError as exc:
        try:
            restored = restore_list(phone, name, station.get("provider"), station=station)
        except (ValueError, OSError, ET.ParseError, subprocess.TimeoutExpired) as back_error:
            reason = str(exc) if str(exc) == str(back_error) else f"{exc} 返回核对也失败。{back_error}"
            raise ValueError(f"{reason} 已停止，未保存此站。") from exc
        if test_recovery and "服务费缺失或重复" in str(exc):
            return None, restored
        if isinstance(exc, SlowCharge):
            raise
        raise ValueError(f"{exc} 已返回列表，未保存异常站点。") from exc
    station["observedAt"] = now.isoformat()
    restored = restore_list(phone, name, station["provider"], station=station)
    station.pop("_priceText", None)
    check(not test_recovery, "未检测出模拟数据缺失。")
    return station, restored


def scroll_test(phone, nodes):
    """只翻一屏再返回。上一屏与下一屏特意留有重叠，便于验证去重。"""
    before = cards(nodes)
    width = max(bounds(n)[2] for n in nodes)
    height = max(bounds(n)[3] for n in nodes)
    x, lower, upper = int(width * .46), int(height * .72), int(height * .49)

    def swipe(start, end):
        phone.foreground()
        adb(*phone.target, "shell", "input", "swipe", str(x), str(start), str(x), str(end), "1200")
        time.sleep(1)
        return phone.wait_page(is_list, "滑动后未识别到充电站列表，暂停操作。")

    check(len(before) >= 2 and height > width, "列表不够完整，无法测试翻页。")
    second = swipe(lower, upper)
    try:
        after = cards(second)
        merged = merge_cards([before, after])
    finally:
        restored = cards(swipe(upper, lower))
    first = before[0][0]["name"]
    return dict(before=len(before), after=len(after),
                overlap=len(before)+len(after)-len(merged), unique=len(merged),
                added=[item["name"] for item in merged[len(before):]],
                restoredFirst=first == restored[0][0]["name"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--open-station", metavar="完整站名", help="仅点击指定的可见站名一次")
    mode.add_argument("--repeat", action="store_true", help="对当前列表再读一次，验证重复卡片合并")
    mode.add_argument("--test-scroll", action="store_true", help="在可见列表向下浏览一屏后回滑，检查去重")
    mode.add_argument("--test-recovery", action="store_true", help="只在内存中模拟费用缺失，核验退回列表")
    mode.add_argument("--test-stations", type=int, choices=(1, 2, 3),
                      help="从当前列表测试前 1 至 3 站并返回，每站只读一屏价格")
    parser.add_argument("--output", type=Path, help="真机测试新建的 JSON 文件")
    args = parser.parse_args()
    check(not args.output or (args.test_stations and not args.output.exists()),
          "输出文件须为新文件，并搭配 --test-stations。")
    phone = Phone()
    nodes = phone.read()
    visible = cards(nodes)
    if args.open_station:
        open_detail(phone, nodes, args.open_station)
        print("已打开", args.open_station)
    elif args.test_scroll:
        print(json.dumps(scroll_test(phone, nodes), ensure_ascii=False))
    elif args.test_recovery:
        first = visible[0][0]["name"]
        station, restored = round_trip(phone, nodes, first, test_recovery=True)
        check(station is None and cards(restored)[0][0]["name"] == first, "未恢复首站。")
        print("模拟服务费缺失已拦截，未写入记录，已返回原列表首站。")
    elif args.test_stations:
        targets = [row["name"] for row in merge_cards([visible])[:args.test_stations]]
        check(len(targets) == args.test_stations, "当前可见站点不足。")
        result = dict(sourceName="高德地图", sourceType="真机界面测试", priceUnit="元/度",
                      note="价格为采集时的页面参考价，数量按高德显示值记录。", stations=[])
        try:
            for name in targets:
                station, nodes = round_trip(phone, nodes, name)
                result["stations"].append(station)
                print(json.dumps(station, ensure_ascii=False), flush=True)
        finally:
            if args.output and result["stations"]:
                with args.output.open("x", encoding="utf-8") as out:
                    json.dump(result, out, ensure_ascii=False, indent=2)
    elif args.repeat:
        again = cards(phone.read())
        merged = merge_cards([visible, again])
        print(json.dumps(dict(reads=[len(visible), len(again)], merged=merged),
                         ensure_ascii=False, indent=2))
    else:
        print(json.dumps([row for row, _ in visible], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, TreeReadError, ET.ParseError, subprocess.TimeoutExpired) as exc:
        sys.exit(str(exc))
