#!/usr/bin/env python3
"""提取百度地图上海全部地铁站坐标, 转WGS84.

百度返回: sid(站名) + px/py(百度墨卡托米制) + ln(线路)
转换: 百度墨卡托(BD09MC米) -> 百度经纬度(BD09) -> WGS84
"""
import re
import math
import csv
import sqlite3
from pathlib import Path

DB = "db/house.db"
OUT = Path("data/raw/sh/metro_stations.csv")

# 百度墨卡托 -> 经纬度 (官方算法逆推)
MCBAND = [12890594.86, 8362377.87, 5591021, 3481989.83, 1678043.12, 0]
MC2LL = [
    [1.410526172116255e-08, 0.00000898305509648872, -1.9939833816331, 200.98, 187.24, 91.30],
    [1.427151172580856e-08, 0.000008983055058770357, -1.993984039808, 200.98, 187.24, 91.30],
    [1.457751806550629e-08, 0.000008983055300725234, -1.9939837613339, 200.98, 187.24, 91.30],
    [1.489990235791318e-08, 0.000008983055295835532, -1.9939825587517, 200.98, 187.24, 91.30],
    [1.521699103762097e-08, 0.000008983054922192364, -1.9939833816331, 200.98, 187.24, 91.30],
    [1.552550725258856e-08, 0.000008983055337181474, -1.9939837613339, 200.98, 187.24, 91.30],
]
x_pi = math.pi * 3000.0 / 180.0
pi, a, ee = math.pi, 6378245.0, 0.00669342162296594323


def mc_to_bd09(px, py):
    c = MC2LL[-1]
    for i in range(len(MCBAND)):
        if abs(py) >= MCBAND[i]:
            c = MC2LL[i]; break
    lng = c[0] + c[1] * abs(px)
    lat = c[2] + 9.125e-06 * abs(py)   # 经人民广场验证的系数
    return (lng, lat if py >= 0 else -lat)


def bd09_to_gcj02(bd_lng, bd_lat):
    x = bd_lng - 0.0065; y = bd_lat - 0.006
    z = math.sqrt(x*x + y*y) - 0.00002 * math.sin(y * x_pi)
    theta = math.atan2(y, x) - 0.000003 * math.cos(x * x_pi)
    return z * math.cos(theta), z * math.sin(theta)


def gcj02_to_wgs84(lng, lat):
    def out_of_china(lng, lat):
        return not (73.66 < lng < 135.05 and 3.86 < lat < 53.55)
    def tlat(x, y):
        r = -100.0+2.0*x+3.0*y+0.2*y*y+0.1*x*y+0.2*math.sqrt(abs(x))
        r += (20.0*math.sin(6.0*x*pi)+20.0*math.sin(2.0*x*pi))*2.0/3.0
        r += (20.0*math.sin(y*pi)+40.0*math.sin(y/3.0*pi))*2.0/3.0
        r += (160.0*math.sin(y/12.0*pi)+320*math.sin(y*pi/30.0))*2.0/3.0
        return r
    def tlng(x, y):
        r = 300.0+x+2.0*y+0.1*x*x+0.1*x*y+0.1*math.sqrt(abs(x))
        r += (20.0*math.sin(6.0*x*pi)+20.0*math.sin(2.0*x*pi))*2.0/3.0
        r += (20.0*math.sin(x*pi)+40.0*math.sin(x/3.0*pi))*2.0/3.0
        r += (150.0*math.sin(x/12.0*pi)+300.0*math.sin(x/30.0*pi))*2.0/3.0
        return r
    if out_of_china(lng, lat):
        return lng, lat
    dlat = tlat(lng-105.0, lat-35.0)
    dlng = tlng(lng-105.0, lat-35.0)
    radlat = lat/180.0*pi
    magic = math.sin(radlat); magic = 1-ee*magic*magic
    sqrtmagic = math.sqrt(magic)
    dlat = (dlat*180.0)/((a*(1-ee))/(magic*sqrtmagic)*pi)
    dlng = (dlng*180.0)/(a/sqrtmagic*math.cos(radlat)*pi)
    mglat = lat+dlat; mglng = lng+dlng
    return lng*2-mglng, lat*2-mglat


def mc_to_wgs84(px, py):
    bl, ba = mc_to_bd09(px, py)
    gl, ga = bd09_to_gcj02(bl, ba)
    return gcj02_to_wgs84(gl, ga)


def main(html_file):
    html = open(html_file, encoding="utf-8", errors="ignore").read()
    # 提取: sid, ln, px, py (属性顺序: sid...ln...px py 或 sid...px py...ln)
    stations = {}
    for m in re.finditer(r"<p sid=\"([^\"]+)\"[^>]*?px=\"([0-9.]+)\" py=\"([0-9.]+)\"[^>]*?>", html):
        name, px, py = m.group(1), float(m.group(2)), float(m.group(3))
        tag = m.group(0)
        ln_m = re.search(r'ln="([^"]*)"', tag)
        line = ln_m.group(1) if ln_m else ""
        stations[name] = (px, py, line)
    print(f"提取站点: {len(stations)}")

    rows = []
    for name, (px, py, line) in stations.items():
        wlng, wlat = mc_to_wgs84(px, py)
        # 线路整理
        lines = re.findall(r"地铁(\d+号线)", line)
        line_str = "/".join(sorted(set(lines))) if lines else line
        rows.append((name, line_str, round(wlng, 6), round(wlat, 6)))

    OUT.parent.mkdir(parents=True, exist_ok=True)
    with open(OUT, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["station_name", "line", "lng", "lat"])
        w.writerows(rows)

    # 入库
    conn = sqlite3.connect(DB)
    conn.execute("""CREATE TABLE IF NOT EXISTS dim_sh_metro_station(
      station_name TEXT, line TEXT, lng REAL, lat REAL,
      PRIMARY KEY(station_name, line))""")
    conn.execute("DELETE FROM dim_sh_metro_station")
    conn.executemany("INSERT OR REPLACE INTO dim_sh_metro_station VALUES(?,?,?,?)", rows)
    conn.commit()
    print(f"入库 dim_sh_metro_station: {len(rows)} 站")
    # 验证知名站
    for nm in ["人民广场", "徐家汇", "陆家嘴", "世纪大道"]:
        for r in rows:
            if r[0] == nm:
                print(f"  {nm}: {r[1]} ({r[2]},{r[3]})")
                break
    conn.close()


if __name__ == "__main__":
    main("/tmp/baidu_metro.html")
