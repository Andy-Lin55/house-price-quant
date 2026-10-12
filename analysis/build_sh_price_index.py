#!/usr/bin/env python3
"""构建上海小区级价格指数 (安居客历史价, 中位数法).

与北京 build_price_index.py 同方法论, 但适配安居客时间结构:
  安居客只展示每年 8-12月(Q4为主), 缺1-7月, 故:
  - 主指数: 年度均价 -> 年度同比(YoY), 每个小区一条年度价格轨迹
  - 辅以季度/月度: 同年内可用月份聚合(中位数), 用于年内节奏
  - 外部校验: 上海全体小区年度涨幅 vs 统计局二手房年度涨幅

产出:
  fact_sh_community_year_price(xq_id, community, year, avg_price, n_month,
                               yoy_return, price_index)
  fact_sh_city_year_price(year, median_price, n_comm, yoy_return, price_index)
"""
import pandas as pd
import numpy as np
import sqlite3

DB = "db/house.db"


def main():
    conn = sqlite3.connect(DB)
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS fact_sh_community_year_price(
      xq_id TEXT, community TEXT, year INTEGER, avg_price REAL, n_month INTEGER,
      yoy_return REAL, price_index REAL, PRIMARY KEY(xq_id, year));
    CREATE TABLE IF NOT EXISTS fact_sh_city_year_price(
      year INTEGER PRIMARY KEY, median_price REAL, n_comm INTEGER,
      yoy_return REAL, price_index REAL);
    CREATE TABLE IF NOT EXISTS fact_sh_community_month_price(
      xq_id TEXT, community TEXT, ym TEXT, avg_price REAL,
      PRIMARY KEY(xq_id, ym));
    """)

    df = pd.read_sql("""
      SELECT xq_id, community, year, month, avg_price
      FROM fact_sh_community_price
      WHERE avg_price > 10000 AND avg_price < 400000
    """, conn)
    df["ym"] = df["year"].astype(str) + "-" + df["month"].astype(str).str.zfill(2)

    # ---- 月度小区价(中位数, 同年多月聚合) ----
    m = df.groupby(["xq_id", "community", "ym"]).agg(
        avg_price=("avg_price", "median")).reset_index()
    conn.execute("DELETE FROM fact_sh_community_month_price")
    m.to_sql("fact_sh_community_month_price", conn, if_exists="append",
             index=False)

    # ---- 年度小区价(年内可得月份均值) ----
    yr = df.groupby(["xq_id", "community", "year"]).agg(
        avg_price=("avg_price", "median"),
        n_month=("month", "nunique")).reset_index()
    yr = yr[yr["n_month"] >= 2]               # 至少2个月才稳
    cov = yr.groupby("xq_id")["year"].transform("nunique")
    yr = yr[cov >= 2]                          # 至少跨2年才能算YoY
    yr = yr.sort_values(["xq_id", "year"])
    yr["yoy_return"] = np.log(
        yr.groupby("xq_id")["avg_price"].pct_change() + 1)
    yr["price_index"] = 100 * np.exp(
        yr.groupby("xq_id")["yoy_return"].cumsum().fillna(0))

    conn.execute("DELETE FROM fact_sh_community_year_price")
    yr[["xq_id", "community", "year", "avg_price", "n_month",
        "yoy_return", "price_index"]].to_sql(
        "fact_sh_community_year_price", conn, if_exists="append", index=False)

    # ---- 城市级年度指数 ----
    city = df.groupby("year").agg(
        median_price=("avg_price", "median"),
        n_comm=("xq_id", "nunique")).reset_index().sort_values("year")
    city["yoy_return"] = np.log(city["median_price"].pct_change() + 1)
    city["price_index"] = 100 * np.exp(city["yoy_return"].cumsum().fillna(0))
    conn.execute("DELETE FROM fact_sh_city_year_price")
    city[["year", "median_price", "n_comm", "yoy_return",
          "price_index"]].to_sql("fact_sh_city_year_price", conn,
                                 if_exists="append", index=False)
    conn.commit()

    # ---- 外部校验: 上海小区年度涨幅 vs 统计局二手房年度涨幅 ----
    chk = pd.read_sql("""
      SELECT c.year, c.yoy_return*100 AS anjuke_ret, p.nbs_secondhand_index_yoy-100 AS nbs_ret
      FROM fact_sh_city_year_price c
      JOIN (SELECT substr(month,1,4) yy, AVG(nbs_secondhand_index_yoy) nbs_secondhand_index_yoy
            FROM fact_macro_panel WHERE city='sh' GROUP BY yy) p
        ON p.yy = CAST(c.year AS TEXT)
      WHERE c.yoy_return IS NOT NULL""", conn)
    corr = chk[["anjuke_ret", "nbs_ret"]].corr().iloc[0, 1] if len(chk) > 1 else float("nan")

    # ---- 报告 ----
    print("===== 上海小区价格指数(安居客) =====")
    print(f"小区数: {yr['xq_id'].nunique()}, 年度记录: {len(yr)}")
    print(f"\n外部校验: 安居客年度涨幅 vs 统计局二手房年度涨幅 相关系数 = {corr:.3f}")
    print("\n===== 城市级年度指数 =====")
    print(city[["year", "median_price", "n_comm", "yoy_return",
                "price_index"]].to_string(index=False))
    # 涨跌幅分布(最近完整年 2025 vs 2024)
    y25 = yr[yr["year"] == 2025].dropna(subset=["yoy_return"])
    if len(y25):
        print(f"\n===== 2025年度 涨幅前5小区 =====")
        print(y25.nlargest(5, "yoy_return")[["community", "avg_price", "yoy_return"]].to_string(index=False))
        print(f"\n===== 2025年度 跌幅前5小区 =====")
        print(y25.nsmallest(5, "yoy_return")[["community", "avg_price", "yoy_return"]].to_string(index=False))
    conn.close()


if __name__ == "__main__":
    main()
