#!/usr/bin/env python3
"""下跌期样本外压力测试 (2021-2022 房价下跌段).

核心问题: 模型在 2021后下跌期是否失效?
设计:
  训练: 2015-2020 (上涨+平稳期)
  测试: 2021 (政策顶/滞胀) + 2022 (下跌)
  对比 OLS vs GBDT, 分年份看样本外R²衰减
  用成交价 unit_price (非挂牌), 避免挂牌粘性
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


def load(conn, city):
    if city == "sh":
        df = pd.read_sql("""
          SELECT unit_price, area, build_year, renovation, elevator,
                 district, deal_date
          FROM fact_paid_transaction
          WHERE city='sh' AND unit_price>10000 AND unit_price<200000
            AND area>20 AND area<500 AND build_year>1940""", conn)
    else:
        df = pd.read_sql("""
          SELECT unit_price, area, build_year, renovation, elevator,
                 district, deal_date
          FROM fact_paid_transaction
          WHERE city='bj' AND unit_price>10000 AND unit_price<200000
            AND area>20 AND area<500 AND build_year>1940""", conn)
    df["year"] = df["deal_date"].str[:4].astype(int)
    df["ln_p"] = np.log(df["unit_price"])
    df["ln_area"] = np.log(df["area"])
    df["age"] = (df["year"] - df["build_year"]).clip(0, 100)
    df["renovation"] = df["renovation"].astype(str).str[:2]
    for c in ["subway"]:
        if c not in df.columns:
            df[c] = 0.0
    return df


def build_pipe(model, cat_cols, num_cols):
    pre = ColumnTransformer([
        ("cat", OneHotEncoder(handle_unknown="ignore", sparse_output=False), cat_cols),
        ("num", "passthrough", num_cols)])
    return Pipeline([("pre", pre), ("m", model)])


def run_city(conn, city, cat_extra):
    df = load(conn, city)
    cat_cols = ["district", "renovation"] + cat_extra
    num_cols = ["ln_area", "age", "elevator"]
    train = df[df["year"] <= 2020]
    results = []
    for test_yr in [2021, 2022]:
        test = df[df["year"] == test_yr]
        if len(test) < 500:
            continue
        # 采样加速(大年份)
        tr = train.sample(min(120000, len(train)), random_state=0)
        te = test.sample(min(30000, len(test)), random_state=0)
        row = {"city": city, "test_year": test_yr, "n_test": len(te)}
        for name, mdl in [("OLS", LinearRegression()),
                          ("GBDT", HistGradientBoostingRegressor(
                              max_iter=300, learning_rate=0.08,
                              max_depth=6, random_state=0))]:
            p = build_pipe(mdl, cat_cols, num_cols)
            p.fit(tr[cat_cols + num_cols], tr["ln_p"])
            pred = p.predict(te[cat_cols + num_cols])
            row[f"{name}_R2"] = r2_score(te["ln_p"], pred)
            row[f"{name}_MAE"] = mean_absolute_error(te["ln_p"], pred)
            # 方向准确率: 预测价相对板块均值的方向
            row[f"{name}_pred_std"] = np.std(pred)
        results.append(row)
    return pd.DataFrame(results)


def main():
    conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    allr = []
    for city in ["sh", "bj"]:
        r = run_city(conn, city, [])
        allr.append(r)
        print(f"\n===== {'上海' if city=='sh' else '北京'} 下跌期压力测试 =====")
        print(r.to_string(index=False))
    pd.concat(allr).to_csv("analysis/downturn_stress_test.csv", index=False)
    conn.close()


if __name__ == "__main__":
    main()
