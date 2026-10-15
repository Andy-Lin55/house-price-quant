#!/usr/bin/env python3
"""补全因子库: 学区 + 小区环境 + 宏观因子.

方法论关键(三类因子检验逻辑不同):
  - 价格类(反转/价值): 月度截面IC (已完成)
  - 学区/环境(慢变量, 小区属性): 截面溢价回归(横截面), 控制地段后看残差溢价
  - 宏观(时序变量, 全小区共享): 时间序列择时/贝塔归因, 看房价收益对宏观的暴露
"""
import pandas as pd
import numpy as np
import sqlite3
from scipy.stats import spearmanr
import statsmodels.formula.api as smf

DB = "db/house.db"
REPORT = []


def sec(t):
    REPORT.append(f"\n{'='*62}\n{t}\n{'='*62}")


# ============ 一、学区因子 (慢变量, 截面溢价) ============
def school_factor(conn):
    sec("一、学区因子 (慢变量, 截面溢价检验)")
    # 学区强区(用板块价格识别 + 先验知识校准)
    bj_school = ["金融街", "德胜门", "万柳", "月坛", "中关村", "双榆树", "和平里", "上地", "海淀"]
    sh_school = ["衡山路", "联洋", "静安寺", "徐家汇", "碧云", "古北", "徐汇"]
    for city, nm, schools in [("bj", "北京", bj_school), ("sh", "上海", sh_school)]:
        df = pd.read_sql("""SELECT community, ym, unit_median, bizcircle, district
          FROM fact_paid_listing_monthly WHERE city=? AND unit_median>10000
          AND unit_median<300000""", conn, params=(city,))
        # 最新月截面: 学区dummy + 控制地段后的溢价
        latest = df["ym"].max()
        sub = df[df["ym"] == latest].copy()
        sub["school"] = sub["bizcircle"].isin(schools).astype(int)
        if sub["school"].sum() < 10:
            REPORT.append(f"\n【{nm}】学区商圈样本不足")
            continue
        # 控制地段(district)后的学区溢价
        sub["ln_p"] = np.log(sub["unit_median"])
        m = smf.ols("ln_p ~ school + C(district)", data=sub).fit(cov_type="HC1")
        coef, t = m.params["school"], m.tvalues["school"]
        prem = (np.exp(coef) - 1) * 100
        REPORT.append(f"\n【{nm}】学区因子 (截面, {latest}):")
        REPORT.append(f"  学区商圈溢价: {prem:+.1f}% (t={t:.1f}, 控制区后)")
        REPORT.append(f"  学区区数: {int(sub['school'].sum())}/{len(sub)}")


# ============ 二、小区环境/品质因子 (慢变量, 截面溢价) ============
def quality_factor(conn):
    sec("二、小区环境/品质因子 (楼龄/电梯/地铁, 截面溢价)")
    # 用链家成交的结构特征, 聚合到小区, 看截面溢价
    for city, nm in [("bj", "北京"), ("sh", "上海")]:
        extra = ", subway" if city == "bj" else ""
        df = pd.read_sql(f"""SELECT community{',community_id' if city=='bj' else ''},
          unit_price, build_year, elevator{extra}, area, district, deal_date
          FROM fact_paid_transaction WHERE city=? AND unit_price>10000
          AND unit_price<200000 AND build_year>1940""", conn, params=(city,))
        df["year"] = df["deal_date"].str[:4].astype(int)
        df["age"] = (df["year"] - df["build_year"]).clip(0, 100)
        df["ln_p"] = np.log(df["unit_price"])
        df["new"] = (df["age"] <= 10).astype(int)        # 次新
        df["old_school"] = ((df["age"] >= 25)).astype(int)  # 老旧
        df["ln_area"] = np.log(df["area"])
        sub_feat = "subway" if city == "bj" else "elevator"
        m = smf.ols(f"ln_p ~ new + old_school + {sub_feat} + ln_area + C(district) + C(year)",
                    data=df).fit(cov_type="HC1")
        REPORT.append(f"\n【{nm}】环境/品质因子 (控制地段+年份):")
        for k, label in [("new", "次新(≤10年)"), ("old_school", "老旧(≥25年)"), (sub_feat, sub_feat)]:
            if k in m.params.index:
                prem = (np.exp(m.params[k]) - 1) * 100
                REPORT.append(f"  {label}: {prem:+.1f}% (t={m.tvalues[k]:.1f})")


# ============ 三、宏观因子 (时序, 择时/贝塔归因) ============
def macro_factor(conn):
    sec("三、宏观因子 (时序变量, 择时/贝塔归因)")
    # 房价城市收益 ~ 宏观因子 (时间序列回归)
    for city, nm in [("bj", "北京"), ("sh", "上海")]:
        # 房价月度收益(链家城市指数)
        px = pd.read_sql("""SELECT ym, unit_median FROM fact_paid_listing_monthly
          WHERE city=? AND unit_median>10000 AND unit_median<300000""", conn, params=(city,))
        px = px.groupby("ym")["unit_median"].median().reset_index().sort_values("ym")
        px["ret"] = np.log(px["unit_median"].pct_change() + 1)
        px["month"] = px["ym"] + "-01"
        # 宏观
        mac = pd.read_sql("""SELECT month, lpr_5y, m1_m2_scissors, real_estate_climate_idx,
          nbs_secondhand_index_mom, credit_impulse FROM fact_macro_panel
          WHERE city=? ORDER BY month""", conn, params=(city,))
        d = px.merge(mac, on="month", how="inner").dropna(subset=["ret"])
        if len(d) < 24:
            REPORT.append(f"\n【{nm}】宏观对齐样本不足({len(d)})")
            continue
        # 房价收益 ~ 宏观因子(滞后1月, 防前视)
        for lag_f in ["lpr_5y", "m1_m2_scissors", "real_estate_climate_idx"]:
            d[lag_f + "_lag"] = d[lag_f].shift(1)
        d = d.dropna()
        X = d[["lpr_5y_lag", "m1_m2_scissors_lag", "real_estate_climate_idx_lag"]]
        X = smf.add_constant(X) if hasattr(smf, 'add_constant') else X
        import statsmodels.api as sm
        X = sm.add_constant(d[["lpr_5y_lag", "m1_m2_scissors_lag", "real_estate_climate_idx_lag"]])
        m = sm.OLS(d["ret"], X).fit(cov_type="HC1")
        REPORT.append(f"\n【{nm}】宏观贝塔归因 (房价月收益 ~ 宏观滞后1月, N={len(d)}):")
        for k in ["lpr_5y_lag", "m1_m2_scissors_lag", "real_estate_climate_idx_lag"]:
            REPORT.append(f"  {k}: {m.params[k]:+.5f} (t={m.tvalues[k]:.1f}, p={m.pvalues[k]:.2f})")
        REPORT.append(f"  R²={m.rsquared:.3f}")


def main():
    conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    REPORT.append("# 补全因子库: 学区 + 环境 + 宏观 检验报告\n")
    school_factor(conn)
    quality_factor(conn)
    macro_factor(conn)
    conn.close()
    text = "\n".join(REPORT)
    with open("analysis/FACTOR_EXTENSION_REPORT.md", "w") as f:
        f.write(text)
    print(text)


if __name__ == "__main__":
    main()
