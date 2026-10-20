#!/usr/bin/env python3
"""估值模型升级: 纳入地铁连续距离 + 学区梯队分级.

升级点:
  北京: school 0/1 -> 学区梯队(T1/T2/T3); subway 保留
  上海: 新增地铁距离(连续, 325站) + near_metro; school 0/1 -> 梯队
对比: 升级前后 R² / 样本外MAE (时序切分: 训练早→测试晚)
"""
import pandas as pd
import numpy as np
import sqlite3
import statsmodels.formula.api as smf
from sklearn.metrics import mean_absolute_error

DB = "db/house.db"
CENTER_BJ = (116.407, 39.904)
CENTER_SH = (121.475, 31.230)

BJ_TIERS = {"T1": ["金融街","德胜门","月坛","什刹海","西长安街"],
            "T2": ["万柳","中关村","双榆树","紫竹院","海淀","知春路"],
            "T3": ["上地","和平里","安定门","东直门","景山"]}
SH_TIERS = {"T1": ["徐家汇","衡山路"],
            "T2": ["联洋","碧云","源深","静安寺"],
            "T3": ["大宁","五角场","张江","潍坊"]}


def hav(lng, lat, c):
    R = 6371
    dlat = np.radians(lat-c[1]); dlng = np.radians(lng-c[0])
    a = np.sin(dlat/2)**2 + np.cos(np.radians(c[1]))*np.cos(np.radians(lat))*np.sin(dlng/2)**2
    return 2*R*np.arcsin(np.sqrt(a))


def metro_dist_sh(lng, lat, metro_xy):
    best = 1e9
    for mx, my in metro_xy:
        d = hav(lng, lat, (mx, my))
        if d < best: best = d
    return best


def tier_of(bc, tiers):
    for t in ["T1", "T2", "T3"]:
        if bc in tiers[t]: return t
    return "无"


def load_bj(conn):
    df = pd.read_sql("""SELECT unit_price, area, build_year, renovation, elevator,
      subway, lng, lat, deal_date, district FROM fact_paid_transaction
      WHERE city='bj' AND unit_price>10000 AND unit_price<200000 AND area>20
      AND area<500 AND build_year>1940 AND deal_date>='2013-01-01' AND lng>0""", conn)
    return df


def load_sh(conn):
    df = pd.read_sql("""SELECT t.unit_price, t.area, t.build_year, t.renovation, t.elevator,
      t.lng, t.lat, t.deal_date, t.district, l.bizcircle FROM fact_paid_transaction t
      LEFT JOIN (SELECT DISTINCT community, bizcircle FROM fact_paid_listing_monthly WHERE city='sh') l
        ON t.community=l.community
      WHERE t.city='sh' AND t.unit_price>10000 AND t.unit_price<200000 AND t.area>20
      AND t.area<500 AND t.build_year>1940 AND t.deal_date>='2015-01-01' AND t.lng>0""", conn)
    return df


def prep(df, city, center, metro_xy=None):
    df = df.copy()
    df["year"] = df["deal_date"].str[:4].astype(int)
    df["ln_p"] = np.log(df["unit_price"]); df["ln_area"] = np.log(df["area"])
    df["age"] = (df["year"] - df["build_year"]).clip(0, 100)
    df["age_c"] = df["age"] - 20; df["age_c2"] = df["age_c"] ** 2
    df["renovation"] = df["renovation"].astype(str).str[:2]
    df["ln_dist"] = np.log(hav(df["lng"].values, df["lat"].values, center).clip(0.5, 100))
    # 学区梯队
    tiers = BJ_TIERS if city == "bj" else SH_TIERS
    if city == "bj":
        # 北京成交无bizcircle: 用经纬度距离梯队板块中心最近者打标
        BJ_BC_GEO = {"金融街":(116.36,39.91),"德胜门":(116.38,39.95),"月坛":(116.35,39.91),
          "什刹海":(116.38,39.94),"西长安街":(116.38,39.91),"万柳":(116.29,39.96),
          "中关村":(116.31,39.98),"双榆树":(116.32,39.97),"紫竹院":(116.30,39.94),
          "海淀":(116.30,39.96),"知春路":(116.33,39.97),"上地":(116.30,40.03),
          "和平里":(116.42,39.96),"安定门":(116.41,39.95),"东直门":(116.43,39.94),"景山":(116.40,39.93)}
        def bj_tier(lng, lat):
            best, bt = 1e9, "无"
            for bc, (bx, by) in BJ_BC_GEO.items():
                d = (lng-bx)**2 + (lat-by)**2
                if d < best:
                    best, bt = d, tier_of(bc, tiers)
            return bt if best < 0.0004 else "无"  # ~0.02度内才算
        df["tier"] = [bj_tier(l, la) for l, la in zip(df["lng"], df["lat"])]
    else:
        df["tier"] = df["bizcircle"].apply(lambda b: tier_of(b, tiers) if pd.notna(b) else "无")
    # 上海地铁距离
    if city == "sh" and metro_xy is not None:
        samp = df.sample(min(80000, len(df)), random_state=0) if len(df) > 80000 else df
        samp = samp.copy()
        samp["metro_dist"] = [metro_dist_sh(l, la, metro_xy) for l, la in zip(samp["lng"], samp["lat"])]
        samp["near_metro"] = (samp["metro_dist"] <= 1.0).astype(int)
        return samp
    if city == "bj":
        df["subway"] = pd.to_numeric(df["subway"], errors="coerce").fillna(0)
    return df


def run(conn):
    metro_xy = pd.read_sql("SELECT lng, lat FROM dim_sh_metro_station", conn).values
    print("="*64)
    print("估值模型升级: 地铁距离 + 学区梯队")
    print("="*64)

    # ---- 北京 ----
    bj = prep(load_bj(conn), "bj", CENTER_BJ)
    # 用连续时间趋势(year_c)替代离散C(year), 解决样本外外推
    bj["year_c"] = bj["year"] - 2015
    tr, te = bj[bj["year"] <= 2017], bj[bj["year"] > 2017].sample(min(50000, (bj["year"]>2017).sum()), random_state=0)
    f0 = "ln_p ~ ln_area + age_c + age_c2 + elevator + subway + ln_dist + C(renovation) + year_c"
    f1 = "ln_p ~ ln_area + age_c + age_c2 + elevator + subway + C(tier) + ln_dist + C(renovation) + year_c"
    m0 = smf.ols(f0, data=tr).fit(); m1 = smf.ols(f1, data=tr).fit()
    mae0 = mean_absolute_error(te["ln_p"], m0.predict(te)); mae1 = mean_absolute_error(te["ln_p"], m1.predict(te))
    print(f"\n【北京】(N={len(bj):,})")
    print(f"  原模型(R²={m0.rsquared:.4f}): 样本外MAE={mae0:.4f}")
    print(f"  升级版(+学区梯队): R²={m1.rsquared:.4f}, 样本外MAE={mae1:.4f} ({(mae1-mae0)/mae0*100:+.1f}%)")
    print(f"  梯队系数: " + ", ".join(f"{t}={np.exp(m1.params[f'C(tier)[T.{t}]'])-1:+.1%}" for t in ["T1","T2","T3"] if f"C(tier)[T.{t}]" in m1.params))

    # ---- 上海 ----
    sh = prep(load_sh(conn), "sh", CENTER_SH, metro_xy)
    sh = sh.dropna(subset=["ln_p","ln_area","age_c","tier"])
    sh["year_c"] = sh["year"] - 2018
    tr, te = sh[sh["year"] <= 2020], sh[sh["year"] > 2020]
    f0 = "ln_p ~ ln_area + age_c + age_c2 + elevator + ln_dist + C(renovation) + year_c"
    f1 = "ln_p ~ ln_area + age_c + age_c2 + elevator + metro_dist + C(tier) + ln_dist + C(renovation) + year_c"
    m0 = smf.ols(f0, data=tr).fit(); m1 = smf.ols(f1, data=tr).fit()
    mae0 = mean_absolute_error(te["ln_p"], m0.predict(te)); mae1 = mean_absolute_error(te["ln_p"], m1.predict(te))
    print(f"\n【上海】(N={len(sh):,})")
    print(f"  原模型(R²={m0.rsquared:.4f}): 样本外MAE={mae0:.4f}")
    print(f"  升级版(+地铁距离+学区梯队): R²={m1.rsquared:.4f}, 样本外MAE={mae1:.4f} ({(mae1-mae0)/mae0*100:+.1f}%)")
    print(f"  地铁系数: 距地铁+1km={np.exp(m1.params['metro_dist'])-1:+.2%}, 梯队: " +
          ", ".join(f"{t}={np.exp(m1.params[f'C(tier)[T.{t}]'])-1:+.1%}" for t in ["T1","T2","T3"] if f"C(tier)[T.{t}]" in m1.params))
    conn.close()


if __name__ == "__main__":
    run(sqlite3.connect(f"file:{DB}?mode=ro", uri=True))
