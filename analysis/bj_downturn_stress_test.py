#!/usr/bin/env python3
"""北京下跌期压力测试 (挂牌面板, 2021-2022).

注意口径: 北京成交数据止2018, 下跌期只能用挂牌面板.
挂牌价在下跌期有粘性(卖方不愿降价), 会系统性低估真实下跌.
训练: 2015-2020  测试: 2021, 2022, 2023(至2月)
因变量: 小区月度挂牌价 unit_median (非成交价)
"""
import pandas as pd
import numpy as np
import sqlite3
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.linear_model import LinearRegression
from sklearn.preprocessing import OneHotEncoder
from sklearn.compose import ColumnTransformer
from sklearn.pipeline import Pipeline
from sklearn.metrics import r2_score, mean_absolute_error

DB = "db/house.db"


def load(conn):
    df = pd.read_sql("""
      SELECT community, district, bizcircle, year, month, ym, unit_median, total_median
      FROM fact_paid_listing_monthly
      WHERE city='bj' AND unit_median>10000 AND unit_median<300000""", conn)
    df = df.sort_values(["community", "ym"])
    g = df.groupby(["community", "year"]).agg(
        unit_price=("unit_median", "median"),
        district=("district", "first"),
        bizcircle=("bizcircle", "first")).reset_index()
    g["ln_p"] = np.log(g["unit_price"])
    g = g.sort_values(["bizcircle", "year"])
    # 防泄漏: 用【上一年】的板块中位价和小区价做特征(T-1期)
    bc = df.groupby(["bizcircle", "year"])["unit_median"].median().reset_index()
    bc["bc_med_lag"] = bc.groupby("bizcircle")["unit_median"].shift(1)
    g = g.merge(bc[["bizcircle", "year", "bc_med_lag"]],
                on=["bizcircle", "year"], how="left")
    g["comm_lag"] = g.groupby("community")["unit_price"].shift(1)  # 上年小区价
    g["ln_bc_med_lag"] = np.log(g["bc_med_lag"])
    g["ln_comm_lag"] = np.log(g["comm_lag"])
    # 价值溢价用上一年的(小区上年价 / 板块上年中位价)
    g["val_premium_lag"] = np.log(g["comm_lag"] / g["bc_med_lag"])
    g = g.dropna(subset=["ln_bc_med_lag", "ln_comm_lag", "val_premium_lag"])
    return g


def build_pipe(model):
    pre = ColumnTransformer([
        ("cat", OneHotEncoder(handle_unknown="ignore", sparse_output=False),
         ["district", "bizcircle"]),
        ("num", "passthrough", ["ln_bc_med_lag", "ln_comm_lag", "val_premium_lag"])])
    return Pipeline([("pre", pre), ("m", model)])


def main():
    conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    df = load(conn)
    train = df[df["year"] <= 2020]
    feats = ["district", "bizcircle", "ln_bc_med_lag", "ln_comm_lag", "val_premium_lag"]
    rows = []
    for test_yr in [2021, 2022, 2023]:
        test = df[df["year"] == test_yr]
        if len(test) < 500:
            continue
        tr = train.sample(min(100000, len(train)), random_state=0)
        row = {"test_year": test_yr, "n_test": len(test)}
        for name, mdl in [("OLS", LinearRegression()),
                          ("GBDT", HistGradientBoostingRegressor(
                              max_iter=300, learning_rate=0.08, max_depth=6,
                              random_state=0))]:
            p = build_pipe(mdl)
            p.fit(tr[feats], tr["ln_p"])
            pred = p.predict(test[feats])
            row[f"{name}_R2"] = r2_score(test["ln_p"], pred)
            row[f"{name}_MAE"] = mean_absolute_error(test["ln_p"], pred)
        rows.append(row)
    R = pd.DataFrame(rows)
    print("===== 北京下跌期压力测试(挂牌价口径, 训练≤2020) =====")
    print("注: 挂牌价下跌期有粘性, R²会系统性偏高(低估真实下跌)")
    print(R.to_string(index=False))
    R.to_csv("analysis/bj_downturn_stress_test.csv", index=False)

    # 附加: 北京挂牌价2020-2023年度走势(印证粘性)
    yr = df.groupby("year")["unit_price"].median()
    print("\n北京挂牌价年度中位数(元/平):")
    for y, v in yr.items():
        print(f"  {y}: {v:.0f}  {'█'*int(v/3000)}")
    conn.close()


if __name__ == "__main__":
    main()
