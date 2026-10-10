#!/usr/bin/env python3
"""土地招拍挂成交数据清洗入库 —— fact_land_auction。

读取 data/raw/{city}/land_*.csv（可多份，按 land_id 去重，新文件优先），
重算 premium_rate / floor_price，入库 db/house.db。

用法：
    python crawler/normalize_land.py [--city bj|sh] [--db db/house.db]
"""

from __future__ import annotations

import argparse
import csv
import glob
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from land_auction import FIELDS, calc_floor_price, calc_premium, to_float  # noqa: E402

LAND_SQL = os.path.join("db", "land_init.sql")


def init_db(conn: sqlite3.Connection) -> None:
    with open(LAND_SQL, encoding="utf-8") as f:
        conn.executescript(f.read())


def load_csvs(city: str) -> list[dict]:
    files = sorted(glob.glob(os.path.join("data", "raw", city, "land_*.csv")))
    if not files:
        return []
    seen: dict[str, dict] = {}
    for path in files:  # 文件名含日期，后扫的（更新的）覆盖同 land_id 旧记录
        with open(path, encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                lid = (r.get("land_id") or "").strip()
                if not lid:
                    continue
                seen[lid] = r
        print(f"读取 {path}（累计唯一 {len(seen)} 条）")
    return list(seen.values())


def clean(r: dict) -> dict:
    start = to_float(r.get("start_price"))
    deal = to_float(r.get("deal_price"))
    area = to_float(r.get("building_area"))
    return {
        "land_id": r["land_id"].strip(),
        "city": (r.get("city") or "").strip(),
        "district": (r.get("district") or "").strip() or None,
        "location": (r.get("location") or "").strip() or None,
        "deal_date": (r.get("deal_date") or "").strip()[:10] or None,
        "start_price": start,
        "deal_price": deal,
        "premium_rate": calc_premium(start, deal),
        "buyer": (r.get("buyer") or "").strip() or None,
        "usage": (r.get("usage") or "").strip() or None,
        "building_area": area,
        "floor_price": calc_floor_price(deal, area),
        "source_url": (r.get("source_url") or "").strip() or None,
        "crawl_ts": (r.get("crawl_ts") or "").strip() or None,
    }


def upsert(conn: sqlite3.Connection, rows: list[dict]) -> int:
    sql = """
        INSERT INTO fact_land_auction
        (land_id, city, district, location, deal_date, start_price, deal_price,
         premium_rate, buyer, usage, building_area, floor_price, source_url, crawl_ts)
        VALUES
        (:land_id, :city, :district, :location, :deal_date, :start_price, :deal_price,
         :premium_rate, :buyer, :usage, :building_area, :floor_price, :source_url, :crawl_ts)
        ON CONFLICT(land_id) DO UPDATE SET
            district=excluded.district, location=excluded.location,
            deal_date=excluded.deal_date, start_price=excluded.start_price,
            deal_price=excluded.deal_price, premium_rate=excluded.premium_rate,
            buyer=excluded.buyer, usage=excluded.usage,
            building_area=excluded.building_area, floor_price=excluded.floor_price,
            source_url=excluded.source_url, crawl_ts=excluded.crawl_ts
    """
    conn.executemany(sql, rows)
    conn.commit()
    return len(rows)


def report(conn: sqlite3.Connection, city: str) -> None:
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*), MIN(deal_date), MAX(deal_date) FROM fact_land_auction WHERE city=?", (city,))
    n, dmin, dmax = cur.fetchone()
    cur.execute("""SELECT COUNT(*) FROM fact_land_auction
                   WHERE city=? AND start_price IS NOT NULL AND deal_price IS NOT NULL""", (city,))
    n_price = cur.fetchone()[0]
    cur.execute("""SELECT COUNT(*) FROM fact_land_auction
                   WHERE city=? AND premium_rate IS NOT NULL""", (city,))
    n_prem = cur.fetchone()[0]
    cur.execute("""SELECT COUNT(*) FROM fact_land_auction
                   WHERE city=? AND floor_price IS NOT NULL""", (city,))
    n_floor = cur.fetchone()[0]
    cur.execute("""SELECT COUNT(*) FROM fact_land_auction
                   WHERE city=? AND (usage LIKE '%住宅%' OR usage LIKE '%居住%' OR usage LIKE '%商品房%')""", (city,))
    n_res = cur.fetchone()[0]
    print(f"[{city}] 入库 {n} 条 | 成交日期 {dmin} ~ {dmax}")
    print(f"      字段完整率: 起/成交价 {n_price}/{n} ({n_price/max(n,1):.0%}), "
          f"溢价率 {n_prem} ({n_prem/max(n,1):.0%}), 楼面价 {n_floor} ({n_floor/max(n,1):.0%})")
    print(f"      住宅类用地 {n_res} 条 ({n_res/max(n,1):.0%})")


def main() -> None:
    ap = argparse.ArgumentParser(description="土地成交清洗入库 fact_land_auction")
    ap.add_argument("--city", choices=["bj", "sh"], default=None, help="默认两城都入")
    ap.add_argument("--db", default=os.path.join("db", "house.db"))
    args = ap.parse_args()

    if not os.path.exists(args.db):
        print(f"数据库不存在: {args.db}", file=sys.stderr)
        sys.exit(1)

    conn = sqlite3.connect(args.db)
    init_db(conn)

    cities = [args.city] if args.city else ["bj", "sh"]
    total = 0
    for city in cities:
        raw = load_csvs(city)
        if not raw:
            print(f"[{city}] 无原始 CSV，跳过")
            continue
        rows = [clean(r) for r in raw]
        n = upsert(conn, rows)
        total += n
        print(f"[{city}] upsert {n} 条")
        report(conn, city)

    conn.close()
    print(f"完成，共处理 {total} 条")


if __name__ == "__main__":
    main()
