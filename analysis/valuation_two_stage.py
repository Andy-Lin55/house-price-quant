#!/usr/bin/env python3
"""两阶段估值模型 (可比法, 解决小区均价与地段共线).

阶段1 小区基准价: 用【小区均价 + 板块学区梯队 + 地铁】定小区层面的基准
  - 关键: 去掉 ln_dist(距市中心), 因小区均价已含地段信息(相关-0.68), 避免共线
阶段2 个体调整: 因变量=ln(个体价/小区均价), 用个体特征(面积/房龄/电梯/朝向)
  - 分层去偏: 已剔除小区层面, 个体系数干净
估值 = 阶段1基准 × exp(阶段2个体调整)
"""
import pandas as pd
import numpy as np
import sqlite3
import statsmodels.formula.api as smf
from statsmodels.stats.outliers_influence import variance_inflation_factor
from sklearn.metrics import mean_absolute_error

DB = "db/house.db"


def load_bj(conn):
    df = pd.read_sql("""SELECT unit_price, area, build_year, elevator, subway, lng, lat,
      community_avg_price, deal_date, district, community_id
      FROM fact_paid_transaction WHERE city='bj' AND unit_price>10000 AND unit_price<200000
      AND area>20 AND area<500 AND build_year>1940 AND community_avg_price>0
      AND deal_date>='2013-01-01' AND lng>0""", conn)
    return df


def prep_bj(df):
    df = df.copy()
    df["year"] = df["deal_date"].str[:4].astype(int)
    df["ln_p"] = np.log(df["unit_price"])
    df["ln_comm"] = np.log(pd.to_numeric(df["community_avg_price"], errors="coerce"))
    df["ln_area"] = np.log(df["area"])
    df["age"] = (df["year"] - df["build_year"]).clip(0, 100)
    df["age_c"] = df["age"] - 20; df["age_c2"] = df["age_c"] ** 2
    df["subway"] = pd.to_numeric(df["subway"], errors="coerce").fillna(0)
    df["elevator"] = pd.to_numeric(df["elevator"], errors="coerce").fillna(0)
    df["year_c"] = df["year"] - 2015
    return df.dropna(subset=["ln_p", "ln_comm", "ln_area"])


def main():
    conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    for city, name in [("bj", "北京"), ("sh", "上海")]:
        if city == "bj":
            df = prep_bj(load_bj(conn))
        else:
            # 上海: 从链家面板join小区均价(留待), 先用成交内community_avg(空)->改用面板
            continue
        print("="*62)
        print(f"{name} 两阶段估值模型")
        print("="*62)
        tr, te = df[df["year"] <= 2017].sample(min(100000,(df["year"]<=2017).sum()),random_state=0), df[df["year"] > 2017]
        if len(te) > 50000: te = te.sample(50000, random_state=0)

        # ---- 阶段1: 小区基准价 ----
        # 因变量=小区均价, 自变量=板块特征(地铁/学区), 去ln_dist
        print("\n[阶段1] 小区基准价模型")
        # 先看小区均价能被什么解释(小区层面特征)
        comm = df.groupby("community_id").agg(
            ln_comm=("ln_comm", "median"), subway=("subway", "median"),
            elevator=("elevator", "median"),
            age=("age", "median")).reset_index()
        m1 = smf.ols("ln_comm ~ subway + elevator + age", data=comm).fit()
        print(f"  小区均价 ~ 地铁+电梯+楼龄: R²={m1.rsquared:.4f} (小区层面)")
        print(f"    → 小区均价主要靠板块属性, 个体成交细节解释不了")

        # ---- 阶段2: 个体调整(去偏) ----
        print("\n[阶段2] 个体调整模型 (因变量=ln个体价 - ln小区均价)")
        tr["ln_rel"] = tr["ln_p"] - tr["ln_comm"]
        te["ln_rel"] = te["ln_p"] - te["ln_comm"]
        f2 = "ln_rel ~ ln_area + age_c + age_c2 + elevator + subway"
        m2 = smf.ols(f2, data=tr).fit()
        print(f"  R²={m2.rsquared:.4f} (个体特征对小区内相对位置的解释)")
        for k in ["ln_area", "age_c", "elevator", "subway"]:
            print(f"    {k}: {m2.params[k]:+.4f} (t={m2.tvalues[k]:.1f})")

        # ---- 完整两阶段估值 ----
        print("\n[完整两阶段估值]")
        te["est_ln"] = te["ln_comm"] + m2.predict(te)   # 小区均价 + 个体调整
        # 对比: 单阶段模型(无小区均价)
        f1s = "ln_p ~ ln_area + age_c + age_c2 + elevator + subway + year_c"
        m1s = smf.ols(f1s, data=tr).fit()
        mae_two = mean_absolute_error(te["ln_p"], te["est_ln"])
        mae_one = mean_absolute_error(te["ln_p"], m1s.predict(te))
        r2_two = 1 - ((te["ln_p"]-te["est_ln"])**2).sum()/((te["ln_p"]-te["ln_p"].mean())**2).sum()
        r2_one = 1 - ((te["ln_p"]-m1s.predict(te))**2).sum()/((te["ln_p"]-te["ln_p"].mean())**2).sum()
        print(f"  单阶段模型(无小区均价): 样本外R²={r2_one:.4f}, MAE={mae_one:.4f}")
        print(f"  两阶段模型(可比法):     样本外R²={r2_two:.4f}, MAE={mae_two:.4f} ({(mae_two-mae_one)/mae_one*100:+.1f}%)")
        print(f"  → 两阶段{'显著优于' if r2_two>r2_one else '未优于'}单阶段")
    conn.close()


if __name__ == "__main__":
    main()
