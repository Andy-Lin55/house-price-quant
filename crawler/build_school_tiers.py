#!/usr/bin/env python3
"""学区梯队自动打标 + 价格单调性验证.

方法: 基于公开常识的学区梯队框架 + 用链家挂牌面板价格反向验证.
学区梯队(板块级代理, 非对口学校精确, 需人工核查):
  T1 顶级学区 / T2 优质学区 / T3 普通学区 / 无学区
产出: dim_community_school(community, city, bizcircle, school_tier, school_name)
价格验证: 各梯队溢价是否单调(T1>T2>T3>无), 控制区+年份.
"""
import pandas as pd
import numpy as np
import sqlite3
import statsmodels.formula.api as smf

DB = "db/house.db"

# 学区梯队框架(板块级, 基于公开常识整理, 标注: 需人工核查最新划片)
# 北京(西城/海淀/东城)
BJ_TIERS = {
    "T1": ["金融街", "德胜门", "月坛", "什刹海", "西长安街"],      # 西城顶级(实验二小/育民/育翔/黄城根)
    "T2": ["万柳", "中关村", "双榆树", "紫竹院", "海淀", "知春路"],  # 海淀优质(中关村一二三小/人大附小)
    "T3": ["上地", "和平里", "安定门", "东直门", "景山"],          # 普通学区
}
# 上海(徐汇/浦东/静安/杨浦)
SH_TIERS = {
    "T1": ["徐家汇", "衡山路"],                 # 徐汇顶级(汇师/高安路一小/建襄/向阳)
    "T2": ["联洋", "碧云", "源深", "静安寺"],    # 浦东进才实验/上实东校, 静安静教院
    "T3": ["大宁", "五角场", "张江", "潍坊"],    # 普通学区
}


def tag_tiers(df, tiers):
    df = df.copy()
    df["school_tier"] = "无学区"
    df["school_name"] = None
    for tier in ["T3", "T2", "T1"]:  # 后写高优先级
        m = df["bizcircle"].isin(tiers[tier])
        df.loc[m, "school_tier"] = tier
    return df


def verify_monotonic(conn, city, tiers):
    df = pd.read_sql("""SELECT community, ym, unit_median, bizcircle, district
      FROM fact_paid_listing_monthly WHERE city=? AND unit_median>10000
      AND unit_median<300000""", conn, params=(city,))
    df = tag_tiers(df, tiers)
    df["ln_p"] = np.log(df["unit_median"])
    df["yq"] = df["ym"].str[:4]
    # 控制区+年份, 各梯队溢价(无学区为基准)
    df["tier"] = pd.Categorical(df["school_tier"], categories=["无学区", "T3", "T2", "T1"])
    m = smf.ols("ln_p ~ C(tier) + C(district) + C(yq)", data=df).fit(cov_type="HC1")
    res = {}
    for t in ["T3", "T2", "T1"]:
        k = f"C(tier)[T.{t}]"
        if k in m.params.index:
            res[t] = ((np.exp(m.params[k]) - 1) * 100, m.tvalues[k])
    return res, df


def main():
    conn = sqlite3.connect(DB)
    # 建打标表
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS dim_community_school(
      community TEXT, city TEXT, bizcircle TEXT, school_tier TEXT, school_name TEXT,
      PRIMARY KEY(community, city));
    """)
    print("="*60)
    print("学区梯队打标 + 价格单调性验证")
    print("="*60)
    for city, nm, tiers in [("bj", "北京", BJ_TIERS), ("sh", "上海", SH_TIERS)]:
        res, df = verify_monotonic(conn, city, tiers)
        # 入库打标
        tagged = df[["community", "bizcircle", "school_tier"]].drop_duplicates("community")
        tagged["city"] = city
        tagged["school_name"] = None
        conn.execute("DELETE FROM dim_community_school WHERE city=?", (city,))
        tagged[["community", "city", "bizcircle", "school_tier", "school_name"]].to_sql(
            "dim_community_school", conn, if_exists="append", index=False)
        conn.commit()
        # 梯队分布
        dist = df.groupby("school_tier")["community"].nunique()
        print(f"\n【{nm}】学区梯队打标 (板块级代理)")
        print(f"  梯队溢价(控制区+年份, 无学区=基准):")
        for t in ["T1", "T2", "T3"]:
            if t in res:
                print(f"    {t}: {res[t][0]:+.1f}% (t={res[t][1]:.1f})")
        mono = all(res.get(t1, (0,))[0] >= res.get(t2, (0,))[0]
                   for t1, t2 in [("T1", "T2"), ("T2", "T3"), ("T3", "无学区")])
        print(f"  单调性(T1>T2>T3): {'✅ 单调' if mono else '⚠️ 非完全单调'}")
        print(f"  覆盖小区: T1={dist.get('T1',0)} T2={dist.get('T2',0)} T3={dist.get('T3',0)} 无={dist.get('无学区',0)}")
    conn.close()


if __name__ == "__main__":
    main()
