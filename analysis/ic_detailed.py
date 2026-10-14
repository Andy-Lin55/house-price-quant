#!/usr/bin/env python3
"""任务3: IC公式 + 完整检验表格.

IC 定义 (Spearman Rank IC):
    IC_t = ρ_s( rank(F_{i,t}), rank(R_{i,t+1}) )
    其中 F_{i,t} 为因子i在t期的值, R_{i,t+1} 为t+1期收益, ρ_s 为 Spearman 秩相关.
    ICIR = mean(IC_t) / std(IC_t)
    t统计量 = ICIR × √N  (N为期数)

内容:
  1. val_premium 因子: 逐月IC序列统计(均值/标准差/最小/最大/胜率/t值/p值)
                     IC衰减(1/2/3月持有期), 分年度IC
  2. 新因子IC检验:
     - discount 议价空间 (上海, (list-deal)/list 聚合到小区月)
     - sentiment 情绪 (followers/view_count 聚合)
"""
import sqlite3
import warnings
import numpy as np
import pandas as pd
from scipy import stats

warnings.filterwarnings("ignore")
DB = "db/house.db"
MIN_OBS = 30


def load_panel(city):
    df = pd.read_sql(
        """SELECT community, ym, year, month, unit_median, total_median, bizcircle, district
           FROM fact_paid_listing_monthly
           WHERE city=? AND unit_median>10000 AND unit_median<300000""",
        sqlite3.connect(DB), params=(city,))
    return df.sort_values(["community", "ym"])


def build_factors(df):
    g = df.groupby("community")
    df["ret"] = g["unit_median"].transform(lambda s: np.log(s / s.shift(1)))
    for h in [1, 2, 3]:  # 前向1/2/3月持有收益
        df[f"ret_fwd{h}"] = g["ret"].transform(
            lambda s: s.shift(-1).rolling(h, min_periods=1).sum().shift(-(h - 1)))
    bc_med = df.groupby(["ym", "bizcircle"])["unit_median"].transform("median")
    df["val_premium"] = np.log(df["unit_median"] / bc_med)
    return df


def ic_series(df, factor, ret_col):
    """逐月 Spearman IC 序列."""
    recs = []
    for ym, sub in df.groupby("ym"):
        sub = sub.dropna(subset=[factor, ret_col])
        if len(sub) < MIN_OBS or sub[factor].nunique() < 5:
            continue
        ic, p = stats.spearmanr(sub[factor], sub[ret_col])
        recs.append({"ym": ym, "ic": ic, "n": len(sub)})
    return pd.DataFrame(recs)


def ic_table(ic, name, city):
    """IC 完整统计表."""
    x = ic["ic"].dropna()
    N = len(x)
    mean, std = x.mean(), x.std()
    icir = mean / std if std > 0 else np.nan
    t = icir * np.sqrt(N)
    p = 2 * (1 - stats.t.cdf(abs(t), N - 1))
    win = (x > 0).mean()
    return {"factor": name, "city": city, "N": N, "mean": mean, "std": std,
            "min": x.min(), "max": x.max(), "win_rate": win,
            "ICIR": icir, "t": t, "p": p}


def decay_and_yearly(df, factor, city):
    """IC衰减(1/2/3月) + 分年度IC."""
    print(f"\n  [{factor}] IC衰减 (持有期):")
    print(f"    {'持有期':<8}{'IC均值':>9}{'ICIR':>8}{'t值':>8}{'胜率':>7}")
    for h in [1, 2, 3]:
        ic = ic_series(df, factor, f"ret_fwd{h}")
        tb = ic_table(ic, factor, city)
        print(f"    {h}月     {tb['mean']:>9.4f}{tb['ICIR']:>8.3f}{tb['t']:>8.2f}{tb['win_rate']:>7.1%}")
    # 分年度
    df2 = df.copy()
    df2["yr"] = df2["ym"].str[:4]
    print(f"    分年度IC(1月持有):")
    print(f"    {'年份':<6}{'IC均值':>9}{'t值':>8}{'胜率':>7}")
    for yr, sub in df2.groupby("yr"):
        ic = ic_series(sub, factor, "ret_fwd1")
        if len(ic) < 4:
            continue
        tb = ic_table(ic, factor, city)
        print(f"    {yr:<6}{tb['mean']:>9.4f}{tb['t']:>8.2f}{tb['win_rate']:>7.1%}")


# ---------- 上海特有: 从成交明细聚合 discount/sentiment 到小区月 ----------
def sh_micro_factors():
    tx = pd.read_sql(
        """SELECT community, substr(deal_date,1,7) ym,
                  list_price, deal_price, followers, view_count
           FROM fact_paid_transaction
           WHERE city='sh' AND list_price>0 AND deal_price>0 AND community IS NOT NULL""",
        sqlite3.connect(DB))
    tx["discount"] = (tx["list_price"] - tx["deal_price"]) / tx["list_price"]
    agg = tx.groupby(["community", "ym"]).agg(
        discount=("discount", "mean"),
        followers=("followers", "mean"),
        view_count=("view_count", "mean"),
        n_deal=("discount", "size")).reset_index()
    return agg


def sh_panel_with_micro():
    panel = load_panel("sh")
    micro = sh_micro_factors()
    df = panel.merge(micro, on=["community", "ym"], how="left")
    df = build_factors(df)
    return df


if __name__ == "__main__":
    print("=" * 72)
    print("IC 公式:  IC_t = ρ_s(rank(F_{i,t}), rank(R_{i,t+1})),  ρ_s=Spearman秩相关")
    print("         ICIR = mean(IC_t)/std(IC_t),  t = ICIR×√N")
    print("=" * 72)

    # ============ val_premium 双城完整检验 ============
    for city in ["bj", "sh"]:
        print(f"\n{'#'*72}\n城市 {city.upper()}  val_premium 因子 完整IC检验")
        df = build_factors(load_panel(city))
        ic = ic_series(df, "val_premium", "ret_fwd1")
        tb = ic_table(ic, "val_premium", city)
        print(f"\n  逐月IC序列统计 (1月持有):")
        print(f"    N={tb['N']}  均值={tb['mean']:.4f}  标准差={tb['std']:.4f}")
        print(f"    最小={tb['min']:.4f}  最大={tb['max']:.4f}  胜率={tb['win_rate']:.1%}")
        print(f"    ICIR={tb['ICIR']:.3f}  t={tb['t']:.2f}  p={tb['p']:.2e}")
        decay_and_yearly(df, "val_premium", city)

    # ============ 上海 discount / sentiment 新因子 ============
    print(f"\n{'#'*72}\n城市 SH  新增微观结构因子 IC检验")
    dfm = sh_panel_with_micro()
    for fac in ["discount", "followers", "view_count"]:
        sub = dfm.dropna(subset=[fac])
        if len(sub) < 1000:
            print(f"\n  [{fac}] 样本不足({len(sub)}), 跳过")
            continue
        ic = ic_series(sub, fac, "ret_fwd1")
        if len(ic) < 6:
            print(f"\n  [{fac}] 有效IC期数不足({len(ic)}), 跳过")
            continue
        tb = ic_table(ic, fac, "sh")
        print(f"\n  [{fac}]  N={tb['N']}  IC均值={tb['mean']:.4f}  ICIR={tb['ICIR']:.3f}  "
              f"t={tb['t']:.2f}  p={tb['p']:.2e}  胜率={tb['win_rate']:.1%}")
        # 衰减
        for h in [1, 2, 3]:
            ich = ic_series(sub, fac, f"ret_fwd{h}")
            tbh = ic_table(ich, fac, "sh")
            print(f"      {h}月持有: IC={tbh['mean']:.4f}  t={tbh['t']:.2f}  胜率={tbh['win_rate']:.1%}")
