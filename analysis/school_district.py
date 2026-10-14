#!/usr/bin/env python3
"""任务4: 学区变量正确建模.

age + age^2 只是楼龄非线性, 不是学区. 正确做法:
  北京: 用 district 质心识别学区强区 (1=东城, 10=西城, 8=海淀 -> 顶级学区),
        构造 school_district dummy 与 学区强度分级(强/中/弱)
  上海: 用 district (徐汇/静安/黄浦/长宁/杨浦 传统教育强区) 构造 dummy
  交互项: age × school_district  (检验"老破小学区"是否比"老破大非学区"更保值)
  用已知典型学区板块/小区做外部验证.

模型:
  log_price ~ log_area + age_c + age_c^2 + school + age_c:school
              + subway + elevator + dist_center + C(year) [+ C(district)]  (HC3稳健SE)
  school=1 表示学区强区. age_c:school 系数>0 且显著 => 学区老房更保值.
"""
import sqlite3
import warnings
import numpy as np
import pandas as pd
import statsmodels.formula.api as smf

warnings.filterwarnings("ignore")
DB = "db/house.db"
CENTER = {"bj": (116.3974, 39.9093), "sh": (121.4737, 31.2304)}
np.random.seed(42)

# 北京 district 数字 -> 名称 (按经纬度质心识别)
BJ_DIST = {1: "东城", 10: "西城", 8: "海淀", 7: "朝阳", 9: "丰台",
           2: "石景山", 6: "昌平", 4: "大兴", 3: "通州", 5: "房山",
           11: "顺义", 12: "门头沟", 13: "怀柔"}
BJ_SCHOOL_STRONG = {"东城", "西城", "海淀"}            # 顶级学区
BJ_SCHOOL_MID = {"朝阳"}                              # 次强(部分学区)
SH_SCHOOL_STRONG = {"徐汇", "静安", "黄浦", "杨浦", "长宁"}  # 传统教育强区


def haversine_km(lng1, lat1, lng2, lat2):
    R = 6371.0
    p1, p2 = np.radians(lat1), np.radians(lat2)
    dp, dl = np.radians(lat2 - lat1), np.radians(lng2 - lng1)
    a = np.sin(dp / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(dl / 2) ** 2
    return 2 * R * np.arcsin(np.sqrt(a))


def load(city, n=120_000):
    df = pd.read_sql(
        """SELECT unit_price, area, build_year, renovation, subway, elevator,
                  lng, lat, district, deal_date, community, community_id
           FROM fact_paid_transaction
           WHERE city=? AND unit_price>5000 AND unit_price<300000
             AND area>10 AND area<600 AND lng IS NOT NULL AND build_year>1900""",
        sqlite3.connect(DB), params=(city,))
    df["year"] = pd.to_datetime(df["deal_date"]).dt.year
    df["log_price"] = np.log(df["unit_price"])
    df["log_area"] = np.log(df["area"])
    df["age"] = (df["year"] - df["build_year"]).clip(0, 120)
    df["dist_center"] = haversine_km(df["lng"], df["lat"], *CENTER[city])
    df["subway"] = df["subway"].fillna(0)
    df["elevator"] = df["elevator"].fillna(0)

    if city == "bj":
        df["dist_name"] = df["district"].astype(str).str.replace(r"\.0$", "", regex=True).map(
            lambda x: BJ_DIST.get(int(float(x)), "其他") if x.replace(".", "").isdigit() else "其他")
        strong, mid = BJ_SCHOOL_STRONG, BJ_SCHOOL_MID
    else:
        df["dist_name"] = df["district"].astype(str)
        strong, mid = SH_SCHOOL_STRONG, set()

    df = df[df["dist_name"] != "其他"].copy() if city == "bj" else df.copy()
    df["school"] = df["dist_name"].isin(strong).astype(int)
    df["school_tier"] = np.where(df["dist_name"].isin(strong), 2,
                                 np.where(df["dist_name"].isin(mid), 1, 0))
    df["age_c"] = df["age"] - df["age"].mean()
    df["age_c2"] = df["age_c"] ** 2
    if len(df) > n:
        df = df.sample(n, random_state=42)
    return df


def fit_and_report(city):
    print(f"\n{'='*72}\n城市 {city.upper()}  学区建模")
    df = load(city)
    print(f"样本={len(df):,}  学区强区占比={df['school'].mean():.1%}")
    print(f"学区强区均价={df[df.school==1]['unit_price'].median():,.0f}  "
          f"非学区={df[df.school==0]['unit_price'].median():,.0f}")

    # 模型1: 仅学区 dummy (不控制district, 看总溢价)
    m1 = smf.ols(
        "log_price ~ log_area + age_c + age_c2 + school + subway + elevator + dist_center + C(year)",
        data=df).fit(cov_type="HC3")
    # 模型2: 学区 dummy + district固定效应 (剔除纯地段, 看学区净效应)
    m2 = smf.ols(
        "log_price ~ log_area + age_c + age_c2 + school + subway + elevator + dist_center + C(year) + C(dist_name)",
        data=df).fit(cov_type="HC3")
    # 模型3: 交互 age × school  (老破小学区保值性)
    m3 = smf.ols(
        "log_price ~ log_area + age_c + age_c2 + school + age_c:school + subway + elevator + dist_center + C(year)",
        data=df).fit(cov_type="HC3")

    def line(mod, var, label):
        b, t, p = mod.params.get(var, np.nan), mod.tvalues.get(var, np.nan), mod.pvalues.get(var, np.nan)
        pct = (np.exp(b) - 1) * 100
        sig = "***" if p < 0.01 else ("**" if p < 0.05 else ("*" if p < 0.1 else ""))
        print(f"    {label:<22}coef={b:+.4f}  溢价={pct:+.2f}%  t={t:+.2f}  p={p:.1e} {sig}")

    print(f"\n  [模型1] 学区总溢价 (不控district):")
    line(m1, "school", "school(学区强区)")
    print(f"  [模型2] 学区净溢价 (控district固定效应):")
    line(m2, "school", "school(学区强区)")
    print(f"\n  [模型3] 学区 × 楼龄交互 (R2={m3.rsquared:.4f}):")
    line(m3, "school", "school(学区主效应)")
    line(m3, "age_c", "age_c(非学区楼龄)")
    line(m3, "age_c:school", "age×school(学区楼龄差)")

    # 学区 vs 非学区: 老房(>25年)与新房(<10年)的价格保持率
    print(f"\n  保值性对比 (中位单价, 同district内):")
    for lbl, cond in [("学区", df.school == 1), ("非学区", df.school == 0)]:
        sub = df[cond]
        new = sub[sub.age < 10]["unit_price"].median()
        old = sub[sub.age > 25]["unit_price"].median()
        keep = old / new if new > 0 else np.nan
        print(f"    {lbl:<6} 新房(<10年)={new:,.0f}  老房(>25年)={old:,.0f}  老/新比={keep:.2f}")

    return df, m3


def validate_bj(df):
    """北京: 海淀万柳/中关村 蜂鸟家园等高价学区社区验证."""
    print(f"\n  [北京外部验证] 海淀/西城/东城 高单价社区 (学区属性):")
    top = (df[df.school == 1].groupby("community_id")
           .agg(p=("unit_price", "median"), n=("unit_price", "size"), d=("dist_name", "first"),
                age=("age", "median"))
           .query("n>50").sort_values("p", ascending=False).head(8))
    for cid, r in top.iterrows():
        print(f"    {r['d']:<4} 社区{str(cid)[:13]:<13} 中位单价={r['p']:,.0f}  楼龄={r['age']:.0f}  n={r['n']}")


def validate_sh(df):
    """上海: 知名学区板块小区验证."""
    print(f"\n  [上海外部验证] 徐汇/静安 高价学区小区:")
    top = (df[df.school == 1].groupby("community")
           .agg(p=("unit_price", "median"), n=("unit_price", "size"), d=("dist_name", "first"),
                age=("age", "median"))
           .query("n>20").sort_values("p", ascending=False).head(10))
    for c, r in top.iterrows():
        print(f"    {r['d']:<4} {str(c)[:16]:<16} 中位单价={r['p']:,.0f}  楼龄={r['age']:.0f}  n={r['n']}")


if __name__ == "__main__":
    df_bj, m_bj = fit_and_report("bj")
    validate_bj(df_bj)
    df_sh, m_sh = fit_and_report("sh")
    validate_sh(df_sh)

    print("\n" + "=" * 72)
    print("学区结论汇总:")
    for city, m in [("bj", m_bj), ("sh", m_sh)]:
        b = m.params.get("school", np.nan)
        bi = m.params.get("age_c:school", np.nan)
        ti = m.tvalues.get("age_c:school", np.nan)
        pi = m.pvalues.get("age_c:school", np.nan)
        print(f"  {city.upper()}: 学区主效应溢价={(np.exp(b)-1)*100:+.2f}%  "
              f"age×school交互={bi:+.5f}(t={ti:.2f}, p={pi:.1e})")
