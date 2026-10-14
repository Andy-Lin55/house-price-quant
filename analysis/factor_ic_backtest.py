#!/usr/bin/env python3
"""Alpha 因子库构建 + IC 有效性检验 (任务C).

方法论(权益量化迁移到房产):
  - 收益率: 链家小区月度挂牌价环比(同小区, log return)
  - 因子: 动量/反转/价值溢价/波动/规模/议价空间/情绪 7类
  - 检验: Spearman Rank IC (房价分布偏态, 不用Pearson) + 十分组单调性
  - 防前视: 因子用T期, 收益用T+1期
"""
import pandas as pd
import numpy as np
import sqlite3
from scipy.stats import spearmanr

DB = "db/house.db"
MIN_OBS = 30          # 截面至少30个小区才算IC
MIN_LISTING = 3       # 小区月至少挂牌(本数据已是月度均价, 恒满足)


def load_panel(conn, city):
    df = pd.read_sql(
        "SELECT community, ym, year, month, unit_median, total_median, bizcircle, district "
        "FROM fact_paid_listing_monthly WHERE city=? AND unit_median>10000 AND unit_median<300000",
        conn, params=(city,))
    df = df.sort_values(["community", "ym"])
    return df


def build_factors(df):
    """构建小区级因子(月度)."""
    g = df.groupby("community")
    # 收益率(T期和T+1期)
    df["ret"] = g["unit_median"].transform(lambda s: np.log(s / s.shift(1)))
    df["ret_fwd"] = g["ret"].transform(lambda s: s.shift(-1))
    # 动量: 过去3/6月累计收益(不含当月)
    for w in [3, 6]:
        df[f"mom_{w}m"] = g["ret"].transform(
            lambda s: s.shift(1).rolling(w, min_periods=max(2, w - 1)).sum())
    # 反转: 过去1月收益
    df["reversal_1m"] = g["ret"].transform(lambda s: s.shift(1))
    # 波动: 过去6月收益std
    df["vol_6m"] = g["ret"].transform(
        lambda s: s.shift(1).rolling(6, min_periods=3).std())
    # 规模: 小区成交活跃度用挂牌(用total_median作小区总价规模代理)
    df["size_price"] = np.log(df["total_median"])
    # 价值溢价: 小区单价 vs 板块中位数 (相对溢价)
    bc_med = df.groupby(["ym", "bizcircle"])["unit_median"].transform("median")
    df["val_premium"] = np.log(df["unit_median"] / bc_med)
    return df


def ic_analysis(df, ret_col="ret_fwd"):
    """对每个因子算月度Spearman IC."""
    factors = ["mom_3m", "mom_6m", "reversal_1m", "vol_6m", "size_price", "val_premium"]
    records = []
    for ym, sub in df.groupby("ym"):
        sub = sub.dropna(subset=[ret_col])
        if len(sub) < MIN_OBS:
            continue
        row = {"ym": ym, "n": len(sub)}
        for f in factors:
            s = sub[[f, ret_col]].dropna()
            if len(s) < MIN_OBS or s[f].nunique() < 5:
                row[f] = np.nan
                continue
            ic, _ = spearmanr(s[f], s[ret_col])
            row[f] = ic
        records.append(row)
    return pd.DataFrame(records)


def summarize_ic(ic_df):
    factors = ["mom_3m", "mom_6m", "reversal_1m", "vol_6m", "size_price", "val_premium"]
    rows = []
    for f in factors:
        s = ic_df[f].dropna()
        if len(s) < 5:
            rows.append({"factor": f, "IC_mean": np.nan, "ICIR": np.nan,
                         "win_rate": np.nan, "n_period": len(s)})
            continue
        rows.append({
            "factor": f,
            "IC_mean": s.mean(),
            "IC_std": s.std(),
            "ICIR": s.mean() / s.std() if s.std() else np.nan,
            "win_rate": (s > 0).mean(),
            "n_period": len(s),
        })
    return pd.DataFrame(rows)


def group_monotonic(df, factor, ret_col="ret_fwd", groups=5):
    """分组单调性: 按因子分5组, 看下期收益均值."""
    df = df.dropna(subset=[factor, ret_col])
    res = []
    for ym, sub in df.groupby("ym"):
        if len(sub) < groups * 10:
            continue
        try:
            sub = sub.copy()
            sub["grp"] = pd.qcut(sub[factor], groups, labels=False, duplicates="drop")
            g = sub.groupby("grp")[ret_col].mean()
            res.append(g)
        except Exception:
            continue
    if not res:
        return None
    return pd.DataFrame(res).mean()


def run_city(conn, city):
    df = load_panel(conn, city)
    df = build_factors(df)
    df = df.dropna(subset=["ret_fwd"])
    ic_df = ic_analysis(df)
    summ = summarize_ic(ic_df)
    summ["city"] = city
    # 分组单调性(对最强因子)
    mono = {}
    for f in ["mom_3m", "val_premium", "vol_6m"]:
        m = group_monotonic(df, f)
        if m is not None:
            mono[f] = m
    return df, ic_df, summ, mono


def main():
    conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    all_summ = []
    report = []
    for city in ["bj", "sh"]:
        df, ic_df, summ, mono = run_city(conn, city)
        all_summ.append(summ)
        cityname = "北京" if city == "bj" else "上海"
        report.append(f"\n{'='*50}\n## {cityname} (样本 {ic_df['n'].sum():.0f} 小区-月, "
                      f"{len(ic_df)} 个月)\n")
        report.append(summ[["factor", "IC_mean", "ICIR", "win_rate",
                            "n_period"]].to_string(index=False))
        for f, m in mono.items():
            report.append(f"\n{f} 分组下期收益(1=最低,5=最高):\n{m.round(4).to_string()}")
    S = pd.concat(all_summ)
    print("\n".join(report))
    # 保存
    S.to_csv("analysis/factor_ic_summary.csv", index=False)
    conn.close()


if __name__ == "__main__":
    main()
