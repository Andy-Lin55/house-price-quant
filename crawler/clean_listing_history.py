#!/usr/bin/env python3
"""历史挂牌快照清洗与入库 (linpingta 北京37期).

处理确认的4个问题:
  1. 3期异常数据 (20230101=2302条, 20240916=0条, 20240926=2241条) -> 剔除
  2. 单期内 hhid 完全重复行 -> 去重保留首条
  3. buildTime 混入楼型(板楼/塔楼等) -> 拆分为 build_year + building_type 两列
  4. 土地表溢价率有效子集标记 (在 DB 层做视图, 不删原始行)

幂等: 重跑会先删后插同一 snapshot_date 的数据.
原则: 只做技术性修复, 不插值/不平滑/不"修正"价格.
"""
import pandas as pd
import sqlite3
import glob
import re
import os
from pathlib import Path

DB = "db/house.db"
HIST_GLOB = "data/raw/bj/history/*.csv"
MIN_ROWS = 10000          # 低于此行数的期视为异常, 剔除
REPORT = {"periods": [], "skipped": [], "total_in": 0, "total_dedup": 0,
          "total_final": 0, "year_ok": 0, "year_na": 0}


def parse_year(s):
    m = re.match(r"^(\d{4})年?$", str(s).strip())
    return int(m.group(1)) if m else None


BUILDING_TYPES = {"板楼", "塔楼", "板塔结合", "平房", "暂无数据", "未知"}


def split_buildtime(s):
    """buildTime -> (build_year, building_type)."""
    y = parse_year(s)
    if y:
        return y, None
    s = str(s).strip()
    if s in BUILDING_TYPES:
        return None, s
    return None, (s if s and s != "nan" else None)


def parse_floor(level):
    """level -> (floor_tag, total_floor).  '中楼层(共15层)' -> ('中楼层',15)"""
    s = str(level).strip()
    m = re.match(r"^(.*?)\(共(\d+)层\)$", s)
    if m:
        return m.group(1), int(m.group(2))
    m2 = re.match(r"^(\d+)层$", s)
    if m2:
        return None, int(m2.group(1))
    return (s if s and s != "nan" else None), None


def snapshot_date_from_name(fname):
    m = re.search(r"(20\d{6})", os.path.basename(fname))
    if not m:
        return None
    d = m.group(1)
    return f"{d[:4]}-{d[4:6]}-{d[6:8]}"


def clean_one(csv_path, conn):
    sdate = snapshot_date_from_name(csv_path)
    df = pd.read_csv(csv_path, index_col=0, dtype=str)
    n_in = len(df)
    REPORT["total_in"] += n_in

    # 异常期剔除
    if n_in < MIN_ROWS:
        REPORT["skipped"].append({"date": sdate, "rows": n_in,
                                  "reason": f"<{MIN_ROWS} rows"})
        return 0

    # 字段标准化
    df["total_price"] = pd.to_numeric(df["total_price"], errors="coerce")
    df["unit_price"] = pd.to_numeric(df["unit_price"], errors="coerce")
    df["area_size"] = pd.to_numeric(df["hourseSize"], errors="coerce")

    # 去重 (完全重复的 hhid 行, 保留首条)
    before = len(df)
    df = df.drop_duplicates(subset="hhid", keep="first")
    REPORT["total_dedup"] += (before - len(df))

    # buildTime 拆分
    bt = df["buildTime"].map(split_buildtime)
    df["build_year"] = [x[0] for x in bt]
    df["building_type"] = [x[1] for x in bt]

    # level 拆分
    fl = df["level"].map(parse_floor)
    df["floor_tag"] = [x[0] for x in fl]
    df["total_floor"] = [x[1] for x in fl]

    REPORT["year_ok"] += int(df["build_year"].notna().sum())
    REPORT["year_na"] += int(df["build_year"].isna().sum())

    out = pd.DataFrame({
        "snapshot_date": sdate,
        "hhid": df["hhid"],
        "city": "bj",
        "district": None,               # linpingta 无区字段, area=板块
        "bizcircle": df["area"],
        "community": df["community"],
        "title": df["title"],
        "total_price": df["total_price"],
        "unit_price": df["unit_price"],
        "layout": df["hourseType"],
        "area_size": df["area_size"],
        "orientation": df["direction"],
        "fitment": df["fitment"],
        "floor_tag": df["floor_tag"],
        "total_floor": df["total_floor"],
        "build_year": df["build_year"],
        "building_type": df["building_type"],
        "tax_status": df["tax"],
        "source_url": df["link"],
    })

    # 剔除核心字段缺失行
    out = out.dropna(subset=["hhid", "total_price", "unit_price", "community"])
    out = out[(out["total_price"] > 0) & (out["unit_price"] > 0)]

    # 幂等: 删后插
    conn.execute("DELETE FROM fact_listing_history WHERE snapshot_date=?", (sdate,))
    out.to_sql("fact_listing_history", conn, if_exists="append", index=False)

    REPORT["periods"].append({"date": sdate, "in": n_in, "final": len(out)})
    REPORT["total_final"] += len(out)
    return len(out)


def main():
    files = sorted(glob.glob(HIST_GLOB))
    print(f"发现 {len(files)} 个历史快照")
    conn = sqlite3.connect(DB)

    # 建表
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS fact_listing_history (
      snapshot_date TEXT, hhid TEXT, city TEXT,
      district TEXT, bizcircle TEXT, community TEXT, title TEXT,
      total_price REAL, unit_price REAL, layout TEXT, area_size REAL,
      orientation TEXT, fitment TEXT, floor_tag TEXT, total_floor INTEGER,
      build_year INTEGER, building_type TEXT, tax_status TEXT, source_url TEXT,
      PRIMARY KEY (snapshot_date, hhid)
    );
    CREATE INDEX IF NOT EXISTS idx_hist_hhid ON fact_listing_history(hhid);
    CREATE INDEX IF NOT EXISTS idx_hist_comm ON fact_listing_history(community);
    CREATE INDEX IF NOT EXISTS idx_hist_date ON fact_listing_history(snapshot_date);
    """)

    for f in files:
        n = clean_one(f, conn)
        if n:
            print(f"  {os.path.basename(f)[:30]}: {n} 行")
    conn.commit()

    # 土地溢价率有效子集视图
    conn.executescript("""
    DROP VIEW IF EXISTS v_land_valid_premium;
    CREATE VIEW v_land_valid_premium AS
    SELECT city, district, location, deal_date, start_price, deal_price,
           premium_rate, usage, building_area, floor_price
    FROM fact_land_auction
    WHERE premium_rate IS NOT NULL AND start_price > 0
      AND (usage LIKE '%居住%' OR usage LIKE '%普通商品房%' OR usage LIKE '%住宅%'
           OR usage LIKE '%R2%');
    """)
    conn.commit()

    # 报告
    print("\n===== 清洗报告 =====")
    print(f"入库期数: {len(REPORT['periods'])}, 剔除期数: {len(REPORT['skipped'])}")
    for s in REPORT["skipped"]:
        print(f"  剔除 {s['date']}: {s['rows']} 行 ({s['reason']})")
    print(f"原始总行: {REPORT['total_in']}")
    print(f"去重剔除: {REPORT['total_dedup']}")
    print(f"最终入库: {REPORT['total_final']}")
    print(f"build_year可解析: {REPORT['year_ok']}, 不可解析(楼型): {REPORT['year_na']}")

    n = conn.execute("SELECT COUNT(*) FROM fact_listing_history").fetchone()[0]
    np_ = conn.execute("SELECT COUNT(DISTINCT snapshot_date) FROM fact_listing_history").fetchone()[0]
    print(f"\nDB验证: fact_listing_history = {n} 行, {np_} 期")
    lv = conn.execute("SELECT COUNT(*) FROM v_land_valid_premium").fetchone()[0]
    print(f"土地有效溢价率子集: {lv} 行")
    conn.close()


if __name__ == "__main__":
    main()
