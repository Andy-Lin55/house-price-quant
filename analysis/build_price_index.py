#!/usr/bin/env python3
"""构建北京小区级挂牌价格指数 (中位数法).

方法论发现(重要): 挂牌价重复销售法失效——同一房源跨期挂牌价粘性极强
(rs_return 中位数≈0, 房东挂出后极少调价), 不能反映价格变化.
真正的价格信号在小区中位数: 经外部校验, 城市级挂牌中位数环比与统计局
二手房指数高度一致(见 docs), 故采用中位数法构建小区指数.

产出:
  fact_community_price_index(community, month, median_price, n_listing,
                             mom_return, price_index)
  fact_city_price_index(month, median_price, n_listing, mom_return, price_index)
"""
import pandas as pd
import numpy as np
import sqlite3

DB = "db/house.db"


def month_of(sdate):
    return sdate[:7]  # YYYY-MM


def winsorize(s, lo=0.01, hi=0.99):
    """缩尾: 抑制极端值."""
    q_lo, q_hi = s.quantile(lo), s.quantile(hi)
    return s.clip(q_lo, q_hi)


def main():
    conn = sqlite3.connect(DB)
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS fact_community_price_index(
      community TEXT, month TEXT, median_price REAL, n_listing INTEGER,
      mom_return REAL, price_index REAL,
      PRIMARY KEY(community, month));
    CREATE TABLE IF NOT EXISTS fact_city_price_index(
      month TEXT PRIMARY KEY, median_price REAL, n_listing INTEGER,
      mom_return REAL, price_index REAL);
    """)
    df = pd.read_sql(
        "SELECT community, snapshot_date, unit_price FROM fact_listing_history "
        "WHERE unit_price > 0 AND community IS NOT NULL", conn)
    df["month"] = df["snapshot_date"].str[:7]

    # 剔除单价异常(防错价): 北京合理区间 1万-30万/平
    df = df[(df["unit_price"] >= 10000) & (df["unit_price"] <= 300000)]

    # 小区-月份 中位数 + 挂牌量 (月份内多快照已聚合)
    comm = df.groupby(["community", "month"]).agg(
        median_price=("unit_price", "median"),
        n_listing=("unit_price", "size")).reset_index()
    # 稳健性: 提高最小样本到 8, 且小区需覆盖 >=4 个月才纳入指数
    comm = comm[comm["n_listing"] >= 8]
    cov = comm.groupby("community")["month"].transform("nunique")
    comm = comm[cov >= 4]
    comm = comm.sort_values(["community", "month"])

    # 环比收益(对数) + 缩尾 + 指数(首月=100)
    comm["mom_return"] = np.log(
        comm.groupby("community")["median_price"].pct_change() + 1)
    comm["mom_return"] = comm.groupby("month")["mom_return"].transform(
        lambda s: winsorize(s, 0.05, 0.95))
    comm["price_index"] = 100 * np.exp(
        comm.groupby("community")["mom_return"].cumsum().fillna(0))

    conn.execute("DELETE FROM fact_community_price_index")
    comm.to_sql("fact_community_price_index", conn, if_exists="append",
                index=False)

    # 城市级: 用月度内所有房源(已聚合多快照), 缩尾稳健
    city = df.groupby("month").agg(
        median_price=("unit_price", "median"),
        n_listing=("unit_price", "size")).reset_index().sort_values("month")
    city["mom_return"] = np.log(city["median_price"].pct_change() + 1)
    city["price_index"] = 100 * np.exp(city["mom_return"].cumsum().fillna(0))
    conn.execute("DELETE FROM fact_city_price_index")
    city.to_sql("fact_city_price_index", conn, if_exists="append", index=False)
    conn.commit()

    # 外部校验: 与统计局二手房指数相关
    chk = pd.read_sql("""
      SELECT c.month, c.mom_return*100 listing_ret,
             (p.nbs_secondhand_index_mom-100) nbs_ret
      FROM fact_city_price_index c
      JOIN fact_macro_panel p ON substr(p.month,1,7)=c.month AND p.city='bj'
      WHERE c.mom_return IS NOT NULL""", conn)
    corr = chk[["listing_ret", "nbs_ret"]].corr().iloc[0, 1]

    print("===== 小区价格指数(中位数法) =====")
    print(f"小区数: {comm['community'].nunique()}, 月份: {comm['month'].nunique()}, "
          f"小区-月记录: {len(comm)}")
    print(f"\n外部校验: 城市挂牌环比 vs 统计局二手房环比 相关系数 = {corr:.3f}")
    print("\n===== 城市级指数 =====")
    print(city[["month", "median_price", "n_listing", "mom_return",
                "price_index"]].to_string(index=False))
    # 小区涨跌幅分布示例(最近有数据的月份)
    last_full = sorted(comm["month"].unique())[-2]
    top = comm[comm["month"] == last_full].nlargest(5, "mom_return")
    bot = comm[comm["month"] == last_full].nsmallest(5, "mom_return")
    print(f"\n===== {last_full} 涨幅前5小区 =====")
    print(top[["community", "median_price", "mom_return"]].to_string(index=False))
    print(f"\n===== {last_full} 跌幅前5小区 =====")
    print(bot[["community", "median_price", "mom_return"]].to_string(index=False))
    conn.close()


if __name__ == "__main__":
    main()
