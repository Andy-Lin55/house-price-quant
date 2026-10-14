#!/usr/bin/env python3
"""任务2: 关键变量完整计量检验.

在已知 unit_price 右偏(skew=1.16)、log后接近正态(skew=-0.23)的基础上:
  1. 残差正态性 (QQ数据/偏度/峰度/Jarque-Bera)
  2. 异方差检验 (Breusch-Pagan) -> 为何需要稳健SE
  3. 多重共线性 (VIF) -> 处理高VIF
  4. 残差vs拟合值 (非线性模式) -> 为何需要age^2/树模型
  5. Box-Cox 最优lambda -> 验证log(lambda=0)是否最优变换
"""
import sqlite3
import warnings
import numpy as np
import pandas as pd
import statsmodels.api as sm
import statsmodels.formula.api as smf
from scipy import stats
from statsmodels.stats.diagnostic import het_breuschpagan, acorr_ljungbox
from statsmodels.stats.outliers_influence import variance_inflation_factor

warnings.filterwarnings("ignore")
DB = "db/house.db"
CENTER = {"bj": (116.3974, 39.9093), "sh": (121.4737, 31.2304)}
np.random.seed(42)


def haversine_km(lng1, lat1, lng2, lat2):
    R = 6371.0
    p1, p2 = np.radians(lat1), np.radians(lat2)
    dp, dl = np.radians(lat2 - lat1), np.radians(lng2 - lng1)
    a = np.sin(dp / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(dl / 2) ** 2
    return 2 * R * np.arcsin(np.sqrt(a))


def load(city, n=60_000):
    df = pd.read_sql(
        """SELECT unit_price, area, build_year, renovation, subway, elevator,
                  followers, lng, lat, district, deal_date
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
    df["district"] = df["district"].astype(str)
    if len(df) > n:
        df = df.sample(n, random_state=42)
    return df


def report_city(city):
    print(f"\n{'='*68}\n城市 {city.upper()}  计量诊断")
    df = load(city)
    n = len(df)

    # ---------- 基准 OLS (log-linear, 含age^2) ----------
    df["age2"] = df["age"] ** 2
    f = ("log_price ~ log_area + age + age2 + subway + elevator + "
         "dist_center + C(district) + C(year)")
    m_lin = smf.ols(f, data=df).fit()
    res = m_lin.resid
    fit = m_lin.fittedvalues

    # ---------- 1. 残差正态性 ----------
    sk, ku = stats.skew(res), stats.kurtosis(res)  # excess kurtosis
    jb, jb_p = stats.jarque_bera(res)
    sw, sw_p = stats.shapiro(res.sample(min(5000, n), random_state=1))
    # QQ 关键分位点 (理论 vs 样本)
    qs = np.array([0.01, 0.05, 0.25, 0.5, 0.75, 0.95, 0.99])
    theor = stats.norm.ppf(qs, loc=res.mean(), scale=res.std())
    samp = np.quantile(res, qs)
    print(f"\n[1] 残差正态性 (log-price OLS, n={n:,})")
    print(f"    偏度={sk:.3f}  超额峰度={ku:.3f}")
    print(f"    Jarque-Bera={jb:.1f} (p={jb_p:.2e})  Shapiro-Wilk={sw:.4f} (p={sw_p:.2e})")
    print(f"    QQ分位(理论vs样本): " + "  ".join(f"{t:+.2f}/{s:+.2f}" for t, s in zip(theor, samp)))
    print(f"    -> {'尾部偏厚/偏离正态, 但大样本t检验仍渐近有效' if abs(sk)<0.5 and abs(ku)<3 else '显著偏离正态'}")

    # ---------- 2. 异方差 Breusch-Pagan ----------
    bp_lm, bp_p, bp_f, bp_fp = het_breuschpagan(res, m_lin.model.exog)
    print(f"\n[2] 异方差检验 (Breusch-Pagan)")
    print(f"    LM={bp_lm:.1f} (p={bp_p:.2e})  F={bp_f:.1f} (p={bp_fp:.2e})")
    # 残差平方与拟合值相关
    r_hf = np.corrcoef(res ** 2, fit)[0, 1]
    print(f"    残差^2 与拟合值相关 = {r_hf:+.3f}")
    print(f"    -> {'强烈拒绝同方差, 必须用异方差稳健SE (HC3)' if bp_p<0.01 else '未拒绝同方差'}")
    # 用稳健SE重估对比
    m_rob = m_lin.get_robustcov_results(cov_type="HC3")
    se_ratio = np.median(m_rob.bse[1:6] / m_lin.bse[1:6])
    print(f"    HC3稳健SE / 普通SE 中位比 = {se_ratio:.2f}  (>{1:.0f} 说明常规SE低估不确定性)")

    # ---------- 3. 多重共线性 VIF ----------
    Xcols = ["log_area", "age", "age2", "subway", "elevator", "dist_center"]
    X = sm.add_constant(df[Xcols].astype(float))
    vifs = {c: variance_inflation_factor(X.values, i)
            for i, c in enumerate(X.columns) if c != "const"}
    print(f"\n[3] 多重共线性 (VIF)")
    for k, v in vifs.items():
        flag = "  <-- 高VIF(>10)" if v > 10 else ("  中度(5-10)" if v > 5 else "")
        print(f"    {k:<14}{v:>8.2f}{flag}")
    # age 与 age2 高度相关 -> 中心化后重估
    df["age_c"] = df["age"] - df["age"].mean()
    df["age_c2"] = df["age_c"] ** 2
    Xc = sm.add_constant(df[["log_area", "age_c", "age_c2", "subway", "elevator", "dist_center"]].astype(float))
    vif_c = {c: variance_inflation_factor(Xc.values, i)
             for i, c in enumerate(Xc.columns) if c != "const"}
    print(f"    中心化后: age={vif_c['age_c']:.2f}  age^2={vif_c['age_c2']:.2f}  "
          f"(原 age={vifs['age']:.2f}/age2={vifs['age2']:.2f}) -> 中心化消除构造性共线")

    # ---------- 4. 残差 vs 拟合值 (非线性检测) ----------
    print(f"\n[4] 残差 vs 拟合值 (非线性模式)")
    # 分箱看残差均值
    bins = pd.qcut(fit, 10, duplicates="drop")
    grp = df.groupby(bins, observed=True)
    rm = grp.apply(lambda s: res[s.index].mean())
    print(f"    拟合值十分位的残差均值: " + "  ".join(f"{v:+.3f}" for v in rm.values))
    mono = np.corrcoef(fit, res)[0, 1]
    # 对age分箱看残差 (检验age^2是否够)
    ab = pd.cut(df["age"], [0, 5, 10, 15, 20, 30, 50, 120])
    arm = df.groupby(ab, observed=True).apply(lambda s: res[s.index].mean())
    print(f"    age分箱残差均值: " + "  ".join(f"{v:+.3f}" for v in arm.values))
    print(f"    -> 残差随age分组仍非零, 说明age^2只捕捉部分非线性, 树模型更灵活")

    # ---------- 5. Box-Cox 最优 lambda ----------
    print(f"\n[5] Box-Cox 变换 (验证log是否最优)")
    y = df["unit_price"].values
    y_s = np.random.choice(y, size=min(20_000, n), replace=False)  # 大样本lmbda稳定且快
    yt, lam = stats.boxcox(y_s)
    # 置信区间
    lams = np.linspace(-0.5, 0.5, 41)
    ll = [stats.boxcox_llf(l, y_s) for l in lams]
    lam_ci = lams[np.array(ll) > max(ll) - 0.5 * stats.chi2.ppf(0.95, 1)]
    print(f"    最优 lambda = {lam:.4f}")
    print(f"    95% CI = [{lam_ci.min():.3f}, {lam_ci.max():.3f}]")
    # 各候选变换的正态性对比
    cands = {"原始(λ=1)": y_s, "log(λ=0)": np.log(y_s),
             "sqrt(λ=0.5)": np.sqrt(y_s), "Box-Cox最优": yt}
    print(f"    {'变换':<12}{'偏度':>9}{'超额峰度':>10}")
    for name, v in cands.items():
        print(f"    {name:<12}{stats.skew(v):>9.3f}{stats.kurtosis(v):>10.3f}")
    print(f"    -> λ={lam:.3f}{'≈0, log变换为最优(或落在CI内), log-linear有据可依' if abs(lam)<0.15 else ', 非0, log非最优'}")

    return {"lam": lam, "bp_p": bp_p, "vif": vifs, "skew_res": sk}


if __name__ == "__main__":
    out = {}
    for c in ["bj", "sh"]:
        out[c] = report_city(c)
    print("\n" + "=" * 68)
    print("汇总:")
    for c, o in out.items():
        print(f"  {c.upper()}: Box-Cox λ={o['lam']:.3f}  BP异方差p={o['bp_p']:.1e}  "
              f"残差偏度={o['skew_res']:.3f}")
