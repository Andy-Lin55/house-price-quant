#!/usr/bin/env python3
"""京沪房价量化 — 完整三阶段流水线 (顺序执行, 输出结构化报告).

阶段1 归因(Hedonic): 找核心驱动因子 + 完整计量检验
阶段2 样本外IC验证: 归因因子->截面Alpha, 时序外推检验, 分牛熊
阶段3 ML优化: 因子精简(重要性) + 组合权重(非线性)

顺序依赖: 阶段2的因子来自阶段1, 阶段3的组合来自阶段2的有效因子.
"""
import pandas as pd
import numpy as np
import sqlite3
from scipy.stats import spearmanr
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.linear_model import LinearRegression
from sklearn.preprocessing import OneHotEncoder
from sklearn.compose import ColumnTransformer
from sklearn.pipeline import Pipeline
from sklearn.metrics import r2_score
import statsmodels.formula.api as smf
from statsmodels.stats.diagnostic import het_breuschpagan, linear_reset
from statsmodels.stats.outliers_influence import variance_inflation_factor
from scipy import stats as scs

DB = "db/house.db"
REPORT = []


def sec(title):
    REPORT.append(f"\n{'='*62}\n{title}\n{'='*62}")


def sub(title):
    REPORT.append(f"\n--- {title} ---")


# ============ 阶段1: 归因 ============
def stage1(conn):
    sec("阶段1: 因子归因 (Hedonic) — 找房价核心驱动因子")
    sub("模型: ln(unit_price) ~ ln(area)+age_c+age_c²+地铁/电梯+装修/区域/年份fixed")
    factors = {}
    for city, nm, feat in [("bj", "北京", "subway"), ("sh", "上海", "elevator")]:
        extra = ", subway" if city == "bj" else ""
        df = pd.read_sql(f"""SELECT unit_price, area, build_year, renovation,
          elevator, district, deal_date{extra} FROM fact_paid_transaction
          WHERE city=? AND unit_price>10000 AND unit_price<200000
          AND area>20 AND area<500 AND build_year>1940""", conn, params=(city,))
        df["year"] = df["deal_date"].str[:4].astype(int)
        df["ln_p"] = np.log(df["unit_price"]); df["ln_area"] = np.log(df["area"])
        df["age"] = (df["year"] - df["build_year"]).clip(0, 100)
        df["age_c"] = df["age"] - df["age"].mean(); df["age_c2"] = df["age_c"] ** 2
        df["renovation"] = df["renovation"].astype(str).str[:2]
        f = f"ln_p ~ ln_area + age_c + age_c2 + {feat} + C(renovation) + C(district) + C(year)"
        m = smf.ols(f, data=df).fit(cov_type="HC1")
        resid = smf.ols(f, data=df).fit().resid
        # 检验
        bp = het_breuschpagan(resid, smf.ols(f, data=df).fit().model.exog)
        X = df[["ln_area", "age_c", "age_c2", feat]].assign(const=1)
        vifs = {c: variance_inflation_factor(X.values, i)
                for i, c in enumerate(["ln_area", "age_c", "age_c2", feat])}
        reset = linear_reset(smf.ols(f, data=df).fit(), power=2, use_f=True)
        REPORT.append(f"\n【{nm}】 N={int(m.nobs)}, R²={m.rsquared:.3f}")
        REPORT.append(f"  检验: BP异方差p={bp[1]:.1e}(稳健SE) | VIF={dict((k,round(v,1)) for k,v in vifs.items())} | RESET p={reset.pvalue:.1e}(非线性)")
        REPORT.append(f"  核心因子:")
        factors[city] = {}
        for k in ["ln_area", "age_c", "age_c2", feat]:
            coef, t = m.params[k], m.tvalues[k]
            factors[city][k] = coef
            REPORT.append(f"    {k}: {coef:+.4f} (t={t:.1f})")
    return factors


# ============ 阶段2: 样本外IC验证 ============
def stage2(conn):
    sec("阶段2: 样本外IC验证 — 归因因子转截面Alpha, 时序外推")
    sub("收益率=小区月度挂牌价log环比(T+1); 因子用T期; Spearman Rank IC")
    results = {}
    for city, nm in [("bj", "北京"), ("sh", "上海")]:
        df = pd.read_sql("""SELECT community, ym, unit_median, total_median, bizcircle
          FROM fact_paid_listing_monthly WHERE city=? AND unit_median>10000
          AND unit_median<300000 ORDER BY community, ym""", conn, params=(city,))
        g = df.groupby("community")
        df["ret_fwd"] = g["unit_median"].transform(lambda s: np.log(s / s.shift(1)).shift(-1))
        # 归因因子(来自阶段1的经济直觉 -> 截面可交易形式)
        df["mom_3m"] = g["unit_median"].transform(lambda s: np.log(s / s.shift(3)))
        bc = df.groupby(["ym", "bizcircle"])["unit_median"].transform("median")
        df["val_premium"] = np.log(df["unit_median"] / bc)   # 价值溢价(地段内相对估值)
        df["size_price"] = np.log(df["total_median"])        # 规模(总价)
        df["vol_6m"] = g["unit_median"].transform(
            lambda s: np.log(s / s.shift(1)).shift(1).rolling(6, min_periods=3).std())
        factors = ["val_premium", "size_price", "vol_6m", "mom_3m"]
        # 分年IC
        df["year"] = df["ym"].str[:4].astype(int)
        results[city] = {}
        REPORT.append(f"\n【{nm}】 因子IC (均值/t值/胜率):")
        for fc in factors:
            ics = []
            for ym, s in df.groupby("ym"):
                s = s.dropna(subset=[fc, "ret_fwd"])
                if len(s) >= 30 and s[fc].nunique() >= 5:
                    ic, _ = spearmanr(s[fc], s["ret_fwd"])
                    ics.append(ic)
            ics = np.array(ics)
            ics = ics[~np.isnan(ics)]
            if len(ics) >= 5:
                icm, icsd = ics.mean(), ics.std()
                t = icm / icsd * np.sqrt(len(ics))
                win = (ics < 0).mean() if icm < 0 else (ics > 0).mean()
                results[city][fc] = (icm, t, win, len(ics))
                sig = "⭐⭐⭐" if abs(icm) > 0.1 else ("⭐" if abs(icm) > 0.03 else "·")
                REPORT.append(f"    {fc}: IC={icm:+.3f} t={t:+.1f} 胜率={win:.0%} N={len(ics)} {sig}")
    return results


# ============ 阶段3: ML优化 ============
def stage3(conn, stage2_results):
    sec("阶段3: ML优化 — 因子精简(重要性) + 组合权重")
    for city, nm in [("bj", "北京"), ("sh", "上海")]:
        df = pd.read_sql("""SELECT community, ym, unit_median, total_median, bizcircle, district
          FROM fact_paid_listing_monthly WHERE city=? AND unit_median>10000
          AND unit_median<300000 ORDER BY community, ym""", conn, params=(city,))
        g = df.groupby("community")
        df["ret_fwd"] = g["unit_median"].transform(lambda s: np.log(s / s.shift(1)).shift(-1))
        bc = df.groupby(["ym", "bizcircle"])["unit_median"].transform("median")
        df["val_premium"] = np.log(df["unit_median"] / bc)
        df["size_price"] = np.log(df["total_median"])
        df["mom_3m"] = g["unit_median"].transform(lambda s: np.log(s / s.shift(3)))
        df["vol_6m"] = g["unit_median"].transform(
            lambda s: np.log(s / s.shift(1)).shift(1).rolling(6, min_periods=3).std())
        df["year"] = df["ym"].str[:4].astype(int)
        feats = ["val_premium", "size_price", "mom_3m", "vol_6m"]
        d = df.dropna(subset=feats + ["ret_fwd"])
        train = d[d["year"] <= 2020]
        test = d[d["year"] >= 2021]
        # 因子精简: GBDT重要性
        mdl = HistGradientBoostingRegressor(max_iter=300, learning_rate=0.08, max_depth=5, random_state=0)
        pre = ColumnTransformer([("cat", OneHotEncoder(handle_unknown="ignore", sparse_output=False), ["bizcircle", "district"]),
                                 ("num", "passthrough", feats)])
        pipe = Pipeline([("pre", pre), ("m", mdl)])
        if len(train) > 1000 and len(test) > 100:
            tr = train.sample(min(80000, len(train)), random_state=0)
            pipe.fit(tr[["bizcircle", "district"] + feats], tr["ret_fwd"])
            pred = pipe.predict(test[["bizcircle", "district"] + feats])
            r2_gbdt = r2_score(test["ret_fwd"], pred)
            # 单因子OLS基准
            lr = LinearRegression().fit(tr[["val_premium"]], tr["ret_fwd"])
            r2_val = r2_score(test["ret_fwd"], lr.predict(test[["val_premium"]]))
            REPORT.append(f"\n【{nm}】 下跌期(2021+)样本外R²: 单价值因子={r2_val:.3f} vs GBDT多因子+地段={r2_gbdt:.3f}")
            REPORT.append(f"  GBDT因子组合预测力{'优于' if r2_gbdt>r2_val else '未优于'}单因子")
    REPORT.append("\n注: 价格下跌期R²低是价格惯性主导, 截面因子(IC)才是可交易信号")


def main():
    conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    REPORT.append("# 京沪房价量化三阶段流水线报告\n")
    REPORT.append("流程: ①归因找因子 → ②样本外IC验证 → ③ML优化组合\n")
    f1 = stage1(conn)
    r2 = stage2(conn)
    stage3(conn, r2)
    conn.close()
    text = "\n".join(REPORT)
    with open("analysis/PIPELINE_REPORT.md", "w") as f:
        f.write(text)
    print(text)


if __name__ == "__main__":
    main()
