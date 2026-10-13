#!/usr/bin/env python3
"""付费数据清洗入库: 链家挂牌面板(全国) + 京沪成交明细.

数据(已验货):
  1. community_listing_2007_2023_national.csv  237万行,123城,小区×月度挂牌
  2. bj_transaction_2002_2018_lianjia.dta      北京成交31.9万条,2002-2018
  3. sh_transaction_2011_2022_lianjia.xlsx     上海成交32.7万条,2011-2022

清洗原则:
  - 价格异常过滤(单价 1000-300000 元/平, 总价 10-100000 万)
  - 时间格式标准化
  - 只保留京沪(全国数据太大, 京沪先行, 其他城市按需扩)
  - 幂等: 删后插
产出:
  fact_paid_listing_monthly   小区×月度挂牌(京沪)
  fact_paid_transaction       京沪成交明细
"""
import pandas as pd
import numpy as np
import sqlite3
import time

DB = "db/house.db"
PAID = "data/raw/paid"


def clean_listing_panel(conn):
    """全国挂牌面板 -> 京沪小区月度挂牌."""
    print("=== 清洗挂牌面板(全国->京沪) ===")
    t0 = time.time()
    df = pd.read_csv(f"{PAID}/community_listing_2007_2023_national.csv",
                     index_col=0, low_memory=False)
    df = df[df["城市"].isin(["北京", "上海"])].copy()
    df["city"] = df["城市"].map({"北京": "bj", "上海": "sh"})
    # 数值化
    for c in ["单价平均价格", "单价中位数价格", "单价最低价格", "单价最高价格",
              "总价平均价格", "总价中位数价格", "总价最低价格", "总价最高价格"]:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    # 时间(挂牌年份可能是"2023"/"2023.0", 挂牌月份是"2023.02"格式)
    df["year"] = pd.to_numeric(df["挂牌年份"].astype(str).str.extract(r"(\d{4})")[0], errors="coerce")
    # 挂牌月份 "2023.02" -> 取小数部分作为月; 纯数字则直接用
    mraw = df["挂牌月份"].astype(str)
    mon = mraw.str.extract(r"\d{4}\.(\d{1,2})")[0]
    mon = mon.fillna(mraw.str.extract(r"^(\d{1,2})$")[0])
    df["month"] = pd.to_numeric(mon, errors="coerce")
    df = df.dropna(subset=["year", "month", "小区"])
    df["year"] = df["year"].astype(int)
    df["month"] = df["month"].astype(int)
    df = df[(df["month"] >= 1) & (df["month"] <= 12)]
    # 价格过滤(单价 元/平: 数据是万/平 -> 转元/平后过滤)
    df["unit_avg"] = df["单价平均价格"] * 10000
    df["unit_median"] = df["单价中位数价格"] * 10000
    df["unit_min"] = df["单价最低价格"] * 10000
    df["unit_max"] = df["单价最高价格"] * 10000
    df["total_median"] = df["总价中位数价格"]
    df = df[(df["unit_median"] >= 1000) & (df["unit_median"] <= 300000)]
    df["ym"] = df["year"].astype(str) + "-" + df["month"].astype(str).str.zfill(2)

    # 同小区同月可能多条(商圈归属不同), 聚合: 价格取中位数, 商圈/区取首个
    df = (df.groupby(["city", "小区", "ym", "year", "month"], as_index=False)
            .agg(district=("区域", "first"), bizcircle=("商圈", "first"),
                 unit_avg=("unit_avg", "median"), unit_median=("unit_median", "median"),
                 unit_min=("unit_min", "median"), unit_max=("unit_max", "median"),
                 total_median=("total_median", "median")))

    out = df[["city", "district", "bizcircle", "小区", "year", "month", "ym",
              "unit_avg", "unit_median", "unit_min", "unit_max",
              "total_median"]].rename(columns={"小区": "community"})
    conn.execute("DELETE FROM fact_paid_listing_monthly")
    out.to_sql("fact_paid_listing_monthly", conn, if_exists="append",
               index=False, chunksize=20000)
    conn.commit()
    print(f"  入库 {len(out)} 行, 耗时 {time.time()-t0:.0f}s")
    print(f"  北京 {len(out[out.city=='bj'])}, 上海 {len(out[out.city=='sh'])}")


def clean_bj_transaction(conn):
    """北京成交明细."""
    print("=== 清洗北京成交 ===")
    df = pd.read_stata(f"{PAID}/bj_transaction_2002_2018_lianjia.dta")
    df["city"] = "bj"
    df["deal_date"] = pd.to_datetime(df["tradetime"], errors="coerce")
    df["community_id"] = df["cid"].astype(str)
    # 字段映射
    out = pd.DataFrame({
        "city": "bj",
        "deal_id": df["id"].astype(str),
        "community_id": df["cid"].astype(str),
        "community": None,  # 北京dta无小区名, 用cid
        "district": df["district"].astype(str),
        "lng": pd.to_numeric(df["lng"], errors="coerce"),
        "lat": pd.to_numeric(df["lat"], errors="coerce"),
        "deal_date": df["deal_date"].dt.strftime("%Y-%m-%d"),
        "deal_price": pd.to_numeric(df["totalprice"], errors="coerce"),
        "list_price": None,
        "unit_price": pd.to_numeric(df["price"], errors="coerce"),
        "deal_cycle": pd.to_numeric(df["dom"], errors="coerce"),
        "followers": pd.to_numeric(df["followers"], errors="coerce"),
        "layout": (df["livingroom"].astype(str) + "室" +
                   df["drawingroom"].astype(str) + "厅"),
        "area": pd.to_numeric(df["square"], errors="coerce"),
        "build_year": pd.to_numeric(df["constructiontime"], errors="coerce"),
        "renovation": df["renovationcondition"].astype(str),
        "subway": pd.to_numeric(df["subway"], errors="coerce"),
        "elevator": pd.to_numeric(df["elevator"], errors="coerce"),
        "community_avg_price": pd.to_numeric(df["communityaverage"],
                                             errors="coerce"),
    })
    out = out[(out["unit_price"] >= 1000) & (out["unit_price"] <= 300000)]
    out = out.dropna(subset=["deal_date", "deal_price"])
    conn.execute("DELETE FROM fact_paid_transaction WHERE city='bj'")
    out.to_sql("fact_paid_transaction", conn, if_exists="append",
               index=False, chunksize=20000)
    conn.commit()
    print(f"  北京成交入库 {len(out)} 行")


def clean_sh_transaction(conn):
    """上海成交明细."""
    print("=== 清洗上海成交 ===")
    df = pd.read_excel(f"{PAID}/sh_transaction_2011_2022_lianjia.xlsx",
                       header=1)
    df["deal_date"] = pd.to_datetime(df["成交日期"], errors="coerce")
    out = pd.DataFrame({
        "city": "sh",
        "deal_id": df["链家编号"].astype(str),
        "community_id": None,
        "community": df["小区"],
        "district": df["区域"],
        "lng": pd.to_numeric(df["经度"], errors="coerce"),
        "lat": pd.to_numeric(df["纬度"], errors="coerce"),
        "deal_date": df["deal_date"].dt.strftime("%Y-%m-%d"),
        "deal_price": pd.to_numeric(df["成交价（万）"], errors="coerce"),
        "list_price": pd.to_numeric(df["挂牌价格（万）"], errors="coerce"),
        "unit_price": pd.to_numeric(df["成交价（万）"], errors="coerce") * 10000 /
                      pd.to_numeric(df["建筑面积（㎡）"], errors="coerce"),
        "deal_cycle": pd.to_numeric(df["成交周期（天）"], errors="coerce"),
        "followers": pd.to_numeric(df["关注（人）"], errors="coerce"),
        "view_count": pd.to_numeric(df["带看（次）"], errors="coerce"),
        "adjust_count": pd.to_numeric(df["调价（次）"], errors="coerce"),
        "layout": df["房屋户型"],
        "area": pd.to_numeric(df["建筑面积（㎡）"], errors="coerce"),
        "build_year": pd.to_numeric(df["建成年代"], errors="coerce"),
        "renovation": df["装修情况"],
        "subway": None,
        "elevator": (df["配备电梯"].astype(str).str.contains("有")).astype(float),
    })
    out = out[(out["unit_price"] >= 1000) & (out["unit_price"] <= 300000)]
    out = out.dropna(subset=["deal_date", "deal_price"])
    conn.execute("DELETE FROM fact_paid_transaction WHERE city='sh'")
    out.to_sql("fact_paid_transaction", conn, if_exists="append",
               index=False, chunksize=20000)
    conn.commit()
    print(f"  上海成交入库 {len(out)} 行")


def main():
    conn = sqlite3.connect(DB)
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS fact_paid_listing_monthly(
      city TEXT, district TEXT, bizcircle TEXT, community TEXT,
      year INTEGER, month INTEGER, ym TEXT,
      unit_avg REAL, unit_median REAL, unit_min REAL, unit_max REAL,
      total_median REAL, PRIMARY KEY(city, community, ym));
    CREATE INDEX IF NOT EXISTS idx_paid_list ON fact_paid_listing_monthly(city, community);
    CREATE TABLE IF NOT EXISTS fact_paid_transaction(
      city TEXT, deal_id TEXT, community_id TEXT, community TEXT, district TEXT,
      lng REAL, lat REAL, deal_date TEXT, deal_price REAL, list_price REAL,
      unit_price REAL, deal_cycle REAL, followers REAL, view_count REAL,
      adjust_count REAL, layout TEXT, area REAL, build_year REAL,
      renovation TEXT, subway REAL, elevator REAL, community_avg_price REAL,
      PRIMARY KEY(city, deal_id));
    CREATE INDEX IF NOT EXISTS idx_paid_tx ON fact_paid_transaction(city, community);
    CREATE INDEX IF NOT EXISTS idx_paid_tx_date ON fact_paid_transaction(deal_date);
    """)
    # view_count/adjust_count列可能不存在于旧表, 容错
    for col in ["view_count REAL", "adjust_count REAL", "community_avg_price REAL"]:
        try:
            conn.execute(f"ALTER TABLE fact_paid_transaction ADD COLUMN {col}")
        except Exception:
            pass
    conn.commit()

    clean_listing_panel(conn)
    clean_bj_transaction(conn)
    clean_sh_transaction(conn)
    conn.close()
    print("\n===== 全部入库完成 =====")


if __name__ == "__main__":
    main()
