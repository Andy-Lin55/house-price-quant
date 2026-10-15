#!/usr/bin/env python3
"""构建北京安居客小区价格指数 (年度同比法, 与上海完全对等).

发现: 安居客挂牌价月度粘性强(月环比大量为0), 月度法噪声大.
改用年度同比(YoY), 与上海build_sh_price_index.py同方法同结构, 京沪完全对等.
产出:
  fact_bj_community_year_price(xq_id, community, year, avg_price, n_month, yoy_return, price_index)
  fact_bj_city_year_price(year, median_price, n_comm, yoy_return, price_index)
"""
import pandas as pd
import numpy as np
import sqlite3

DB = "db/house.db"


def main():
    conn = sqlite3.connect(DB)
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS fact_bj_community_year_price(
      xq_id TEXT, community TEXT, year INTEGER, avg_price REAL, n_month INTEGER,
      yoy_return REAL, price_index REAL, PRIMARY KEY(xq_id, year));
    CREATE TABLE IF NOT EXISTS fact_bj_city_year_price(
      year INTEGER PRIMARY KEY, median_price REAL, n_comm INTEGER,
      yoy_return REAL, price_index REAL);
    """)
    df = pd.read_sql("""
      SELECT xq_id, community, year, month, avg_price
      FROM fact_bj_community_price
      WHERE avg_price>10000 AND avg_price<300000""", conn)

    # 年度小区价(年内可得月份中位数)
    yr = df.groupby(["xq_id", "community", "year"]).agg(
        avg_price=("avg_price", "median"),
        n_month=("month", "nunique")).reset_index()
    yr = yr[yr["n_month"] >= 1]
    cov = yr.groupby("xq_id")["year"].transform("nunique")
    yr = yr[cov >= 2]                          # 至少跨2年
    yr = yr.sort_values(["xq_id", "year"])
    yr["yoy_return"] = np.log(yr.groupby("xq_id")["avg_price"].pct_change() + 1)
    yr["price_index"] = 100 * np.exp(yr.groupby("xq_id")["yoy_return"].cumsum().fillna(0))

    conn.execute("DELETE FROM fact_bj_community_year_price")
    yr[["xq_id", "community", "year", "avg_price", "n_month", "yoy_return",
        "price_index"]].to_sql("fact_bj_community_year_price", conn,
                               if_exists="append", index=False)

    # 城市级年度(链式: 用共同小区消除样本变动)
    df2 = df.sort_values(["xq_id", "year"])
    yr_c = df2.groupby(["xq_id", "year"])["avg_price"].median().reset_index()
    yr_c["prev"] = yr_c.groupby("xq_id")["avg_price"].shift(1)
    yr_c = yr_c.dropna()
    yr_c["log_ret"] = np.log(yr_c["avg_price"] / yr_c["prev"])
    yr_c = yr_c[yr_c["log_ret"].abs() < 0.8]
    city = yr_c.groupby("year").agg(
        yoy_return=("log_ret", "median"),
        n_comm=("xq_id", "nunique")).reset_index().sort_values("year")
    abs_p = df2.groupby("year")["avg_price"].median().reset_index()
    city = city.merge(abs_p.rename(columns={"avg_price": "median_price"}), on="year", how="left")
    city["price_index"] = 100 * np.exp(city["yoy_return"].cumsum().fillna(0))
    conn.execute("DELETE FROM fact_bj_city_year_price")
    city[["year", "median_price", "n_comm", "yoy_return",
          "price_index"]].to_sql("fact_bj_city_year_price", conn,
                                 if_exists="append", index=False)
    conn.commit()

    # 外部校验: 安居客年度涨幅 vs 统计局二手房年度涨幅
    chk = pd.read_sql("""
      SELECT c.year, c.yoy_return*100 anjuke_ret, p.nbs_yoy-100 nbs_ret
      FROM fact_bj_city_year_price c
      JOIN (SELECT CAST(substr(month,1,4) AS INTEGER) yy,
            AVG(nbs_secondhand_index_yoy) nbs_yoy
            FROM fact_macro_panel WHERE city='bj' GROUP BY yy) p ON p.yy=c.year
      WHERE c.yoy_return IS NOT NULL""", conn)
    corr = chk[["anjuke_ret", "nbs_ret"]].corr().iloc[0, 1] if len(chk) > 1 else float("nan")

    print("===== 北京安居客小区价格指数(年度法, 与上海对等) =====")
    print(f"小区数: {yr['xq_id'].nunique()}, 年度记录: {len(yr)}")
    print(f"外部校验: 安居客年度涨幅 vs 统计局二手房年度涨幅 相关系数 = {corr:.3f}")
    print("\n===== 城市级年度指数 =====")
    print(city.to_string(index=False))
    # 涨跌幅分布(2024 vs 2023)
    y24 = yr[yr["year"] == 2024].dropna(subset=["yoy_return"])
    if len(y24):
        print(f"\n===== 2024年度 涨幅前5小区 =====")
        print(y24.nlargest(5, "yoy_return")[["community", "avg_price", "yoy_return"]].to_string(index=False))
        print(f"\n===== 2024年度 跌幅前5小区 =====")
        print(y24.nsmallest(5, "yoy_return")[["community", "avg_price", "yoy_return"]].to_string(index=False))
    conn.close()


if __name__ == "__main__":
    main()
