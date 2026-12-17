"""Export latest local snapshots for the Android app and optionally resolve POIs."""
import json
import os
from pathlib import Path
import time

import amap_lookup
import amap_secret
import storage


def main():
    data_home = Path(os.environ["LOCALAPPDATA"]) / "ChargeTime"
    stations = storage.list_stations(data_home / "stations.sqlite3")
    verified_path = Path(__file__).resolve().parent / "verified_station_coordinates.json"
    verified_rows = json.loads(verified_path.read_text(encoding="utf-8"))["stations"]
    verified_by_id = {row["id"]: row for row in verified_rows}
    key = amap_secret.read_key(data_home)
    if not key:
        raise SystemExit("未配置高德 Key")
    result, resolved, errors = [], 0, 0
    fields = ("id", "name", "address", "type", "provider", "observedAt", "periods")
    for index, station in enumerate(stations, 1):
        row = {field: station.get(field) for field in fields}
        row.update(longitude=None, latitude=None)
        verified = verified_by_id.get(row["id"])
        if verified and row["name"] == verified["name"] and row["address"] == verified["address"]:
            row.update(longitude=verified["longitude"], latitude=verified["latitude"])
            resolved += 1
            result.append(row)
            if index % 25 == 0 or index == len(stations):
                print(f"已查询 {index}/{len(stations)}，确认坐标 {resolved}，接口错误 {errors}", flush=True)
            continue
        try:
            data = amap_lookup._successful(amap_lookup._inputtips(key, station["name"], "南通市"))
            tips = data.get("tips")
            if not isinstance(tips, list):
                raise ValueError("高德输入提示格式异常")
            points = {}
            for tip in tips:
                item = amap_lookup._inputtip_candidate(tip, station["name"], station["address"], "南通市")
                if item and item[0] == 0:
                    point = item[1]
                    points[point["poiId"]] = point
            if len(points) == 1:
                point = next(iter(points.values()))
                row.update(longitude=point["longitude"], latitude=point["latitude"])
                resolved += 1
        except ValueError:
            errors += 1
            if errors >= 5:
                raise SystemExit("高德查询连续发生错误，已停止，未生成数据文件。") from None
        result.append(row)
        if index % 25 == 0 or index == len(stations):
            print(f"已查询 {index}/{len(stations)}，确认坐标 {resolved}，接口错误 {errors}", flush=True)
        if index < len(stations):
            time.sleep(0.35)
    output = Path(__file__).resolve().parent / "android-app" / "assets" / "stations.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps({"stations": result}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"已导出 {len(result)} 站，其中 {resolved} 站有经过核对的坐标。", flush=True)


if __name__ == "__main__":
    main()
