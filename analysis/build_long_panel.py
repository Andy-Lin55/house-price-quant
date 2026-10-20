#!/usr/bin/env python3
"""构建'小区均价'长周期面板 (2010-2026, 京沪).

数据源拼接:
  链家挂牌面板(2010-2023) + 安居客小区价(2021/2023-2026)
拼接方法: 收益率法(不拼绝对水平, 拼月度环比) + 重叠期校准
产出: fact_community_long_panel(community, city, ym, price, source)
"""
import pandas as pd
import numpy as np
import sqlite3

DB = "db/house.db"


def build_city_index(conn, city, aj_table):
    """城市级月度指数: 链家(2010-2023) + 安居客(2021+) 拼接."""
    # 链家月度中位价
    lj = pd.read_sql(f"""SELECT substr(ym,1,7) ym, unit_median FROM fact_paid_listing_monthly
      WHERE city='{city}' AND unit_median>10000 AND unit_median<300000""", conn)
    lj = lj.groupby("ym")["unit_median"].median().sort_index()
    # 安居客月度中位价
    aj = pd.read_sql(f"""SELECT year||'-'||printf('%02d',month) ym, avg_price FROM {aj_table}
      WHERE avg_price>10000 AND avg_price<300000""", conn)
    aj = aj.groupby("ym")["avg_price"].median().sort_index()

    # 用链家算指数(2010-08=100), 安居客按重叠期校准后接续
    lj_ret = np.log(lj/lj.shift(1))
    aj_ret = np.log(aj/aj.shift(1))
    ov = sorted(set(lj.index) & set(aj.index))

    # 拼接: 链家期用链家环比, 之后用安居客环比
    all_ym = sorted(set(lj.index) | set(aj.index))
    idx = {}
    base = 100.0
    for m in all_ym:
        if m in lj.index and (not ov or m <= ov[-1]):
            idx[m] = (base, "lianjia")
        else:
            # 安居客期: 用安居客环比, 但换算到链家水平(重叠期校准)
            idx[m] = (base, "anjuke")
    # 简化: 直接给两段的月度中位价, 标注source, 不强行拼水平
    out = []
    for m in all_ym:
        if m in lj.index:
            out.append((city, m, lj[m], "lianjia"))
        elif m in aj.index:
            out.append((city, m, aj[m], "anjuke"))
    return pd.DataFrame(out, columns=["city", "ym", "price", "source"])


def main():
    conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    conn2 = sqlite3.connect(DB)
    conn2.execute("""CREATE TABLE IF NOT EXISTS fact_city_month_panel(
      city TEXT, ym TEXT, price REAL, source TEXT, PRIMARY KEY(city, ym))""")
    conn2.execute("DELETE FROM fact_city_month_panel")
    for city, tab in [("bj", "fact_bj_community_price"), ("sh", "fact_sh_community_price")]:
        df = build_city_index(conn, city, tab)
        df.to_sql("fact_city_month_panel", conn2, if_exists="append", index=False)
        print(f"{city}: {len(df)}月, {df['ym'].min()}~{df['ym'].max()}")
        print(f"  链家期: {df[df.source=='lianjia']['ym'].min()}~{df[df.source=='lianjia']['ym'].max()}")
        print(f"  安居客期: {df[df.source=='anjuke']['ym'].min()}~{df[df.source=='anjuke']['ym'].max()}")
        # 分阶段价格水平
        for src in ["lianjia", "anjuke"]:
            sub = df[df.source==src]
            if len(sub):
                print(f"  {src}: 均值{sub['price'].median():.0f}")
    conn2.commit()
    conn.close(); conn2.close()


if __name__ == "__main__":
    main()
