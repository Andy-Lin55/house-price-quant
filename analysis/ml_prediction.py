#!/usr/bin/env python3
"""任务1: 全样本 ML 预测模型 (北京/上海分别建模).

- 全样本(所有有效年份), log(unit_price) 为因变量
- 特征: log_area, age, age^2, 装修, 地铁, 电梯, followers, 空间特征(到市中心/最近商圈距离),  district
- 模型: OLS(基准) / Ridge / RandomForest / XGBoost
- 切分: 时间序列切分 (early years 训练, later years 测试), 防前视
- 输出: 训练/测试 R2, RMSE, MAE, 特征重要性, OOS提升
"""
import sqlite3
import warnings
import numpy as np
import pandas as pd
from sklearn.linear_model import LinearRegression, RidgeCV
from sklearn.ensemble import RandomForestRegressor, HistGradientBoostingRegressor
from sklearn.metrics import r2_score, mean_squared_error, mean_absolute_error
from sklearn.preprocessing import StandardScaler
# 说明: 系统无libomp无法加载xgboost, 采用 HistGradientBoostingRegressor
# (sklearn原生GBDT, 与XGBoost/LightGBM同为直方图提升树, 性能相当, 无需外部依赖)
GBDT = HistGradientBoostingRegressor  # XGBoost 等价替代

warnings.filterwarnings("ignore")
DB = "db/house.db"

# 城市中心 (天安门 / 人民广场)
CENTER = {"bj": (116.3974, 39.9093), "sh": (121.4737, 31.2304)}

# 时序切分点 (北京2018数据少, 用2016切; 上海2019+为主力后期, 用2018切)
SPLIT_YEAR = {"bj": 2016, "sh": 2018}
SAMPLE_N = 120_000  # ML加速采样


def haversine_km(lng1, lat1, lng2, lat2):
    R = 6371.0
    p1, p2 = np.radians(lat1), np.radians(lat2)
    dp = np.radians(lat2 - lat1)
    dl = np.radians(lng2 - lng1)
    a = np.sin(dp / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(dl / 2) ** 2
    return 2 * R * np.arcsin(np.sqrt(a))


def load(city):
    df = pd.read_sql(
        """SELECT unit_price, area, build_year, renovation, subway, elevator,
                  followers, lng, lat, district, deal_date
           FROM fact_paid_transaction
           WHERE city=? AND unit_price>5000 AND unit_price<300000
             AND area>10 AND area<600 AND lng IS NOT NULL AND build_year IS NOT NULL
             AND build_year>1900 AND build_year<=2022""",
        sqlite3.connect(DB), params=(city,))
    df["year"] = pd.to_datetime(df["deal_date"]).dt.year
    df["log_price"] = np.log(df["unit_price"])
    df["log_area"] = np.log(df["area"])
    df["age"] = (df["year"] - df["build_year"]).clip(0, 120)
    df["age2"] = df["age"] ** 2
    df["dist_center"] = haversine_km(df["lng"], df["lat"], *CENTER[city])
    df["log_followers"] = np.log1p(df["followers"].fillna(0))
    df["subway"] = df["subway"].fillna(0)
    df["elevator"] = df["elevator"].fillna(0)

    # 装修 -> 数值等级 (bj数字/上海文字), 统一映射
    if city == "bj":
        ren_map = {0: 0, 1: 1, 2: 2, 3: 3, 4: 4}  # 0其他1简2?3精4豪(按均价排序后修正)
    else:
        ren_map = {"其他": 1, "毛坯": 0, "简装": 2, "精装": 3}
    df["renovation"] = df["renovation"].map(ren_map).fillna(1)

    # district one-hot (高频类目, 上海去掉'上海周边')
    df = df[df["district"].notna()]
    if city == "sh":
        df = df[df["district"] != "上海周边"]
    df["district"] = df["district"].astype(str)
    return df


def build_xy(df):
    feats = ["log_area", "age", "age2", "renovation", "subway", "elevator",
             "log_followers", "dist_center", "lng", "lat", "year"]
    dummies = pd.get_dummies(df["district"], prefix="d", drop_first=True)
    X = pd.concat([df[feats].reset_index(drop=True),
                   dummies.reset_index(drop=True)], axis=1)
    return X, df["log_price"].values


def metrics(y, p):
    return {"R2": r2_score(y, p),
            "RMSE": np.sqrt(mean_squared_error(y, p)),
            "MAE": mean_absolute_error(y, p)}


def run_city(city):
    print(f"\n{'='*68}\n城市: {city.upper()}  时序切分: 训练<={SPLIT_YEAR[city]-1 if city=='bj' else SPLIT_YEAR[city]}, 测试之后")
    df = load(city)
    cut = SPLIT_YEAR[city]
    if city == "bj":
        train = df[df["year"] <= 2015].copy()
        test = df[df["year"] >= 2016].copy()
    else:
        train = df[df["year"] <= 2018].copy()
        test = df[df["year"] >= 2019].copy()
    print(f"全样本={len(df):,}  训练={len(train):,}({train['year'].min()}-{train['year'].max()})  "
          f"测试={len(test):,}({test['year'].min()}-{test['year'].max()})")

    # ML 采样加速 (时间分层抽样, 保持年份分布)
    if len(train) > SAMPLE_N:
        train_ml = train.groupby("year", group_keys=False).apply(
            lambda s: s.sample(frac=SAMPLE_N / len(train), random_state=42))
    else:
        train_ml = train
    test_ml = test.sample(n=min(50_000, len(test)), random_state=42) if len(test) > 50_000 else test
    print(f"ML采样: 训练={len(train_ml):,} 测试={len(test_ml):,}")

    Xtr, ytr = build_xy(train_ml)
    Xte, yte = build_xy(test_ml)
    Xte = Xte.reindex(columns=Xtr.columns, fill_value=0)
    results = {}

    # ---- OLS ----
    ols = LinearRegression().fit(Xtr, ytr)
    results["OLS"] = (metrics(ytr, ols.predict(Xtr)), metrics(yte, ols.predict(Xte)))

    # ---- Ridge ----
    sc = StandardScaler().fit(Xtr)
    ridge = RidgeCV(alphas=np.logspace(-3, 3, 13)).fit(sc.transform(Xtr), ytr)
    results["Ridge"] = (metrics(ytr, ridge.predict(sc.transform(Xtr))),
                        metrics(yte, ridge.predict(sc.transform(Xte))))

    # ---- RandomForest ----
    rf = RandomForestRegressor(n_estimators=200, max_depth=12, min_samples_leaf=20,
                               max_features=0.6, n_jobs=-1, random_state=42).fit(Xtr, ytr)
    results["RF"] = (metrics(ytr, rf.predict(Xtr)), metrics(yte, rf.predict(Xte)))

    # ---- XGBoost (HistGradientBoosting 等价替代) ----
    xg = GBDT(max_iter=500, max_depth=6, learning_rate=0.06,
              max_leaf_nodes=31, l2_regularization=2.0, min_samples_leaf=40,
              early_stopping=True, validation_fraction=0.1, n_iter_no_change=40,
              random_state=42)
    xg.fit(Xtr, ytr)
    results["XGB"] = (metrics(ytr, xg.predict(Xtr)), metrics(yte, xg.predict(Xte)))

    print(f"\n{'模型':<8}{'训练R2':>9}{'测试R2':>9}{'测试RMSE':>11}{'测试MAE':>10}{'OOS提升vsOLS':>14}")
    base = results["OLS"][1]["R2"]
    for name, (tr, te) in results.items():
        lift = (te["R2"] - base) / abs(base) * 100 if base != 0 else np.nan
        print(f"{name:<8}{tr['R2']:>9.4f}{te['R2']:>9.4f}{te['RMSE']:>11.4f}{te['MAE']:>10.4f}{lift:>13.1f}%")

    # ---- 滚动前向验证 (Rolling-Origin): 更稳健的时序评估 ----
    # 每个测试年只用其之前的所有年份训练, 模拟真实"用历史预测未来"
    print("\n滚动前向验证 (每年用之前全部年份训练, OLS vs XGB):")
    ro_years = sorted(df["year"].unique())
    ro_years = [y for y in ro_years if y >= (2014 if city == "bj" else 2017)]
    print(f"  {'年份':<6}{'OLS_R2':>9}{'XGB_R2':>9}{'XGB-OLS':>9}")
    ro_diff = []
    for y in ro_years:
        tr = df[df["year"] < y]
        te = df[df["year"] == y]
        if len(tr) < 20000 or len(te) < 1000:
            continue
        tr_s = tr.sample(n=min(80_000, len(tr)), random_state=0)
        te_s = te.sample(n=min(20_000, len(te)), random_state=0)
        Xt, yt = build_xy(tr_s); Xv, yv = build_xy(te_s)
        Xv = Xv.reindex(columns=Xt.columns, fill_value=0)
        o = LinearRegression().fit(Xt, yt)
        g = GBDT(max_iter=400, max_depth=6, learning_rate=0.06, max_leaf_nodes=31,
                 l2_regularization=2.0, min_samples_leaf=40, random_state=0).fit(Xt, yt)
        ro, rg = r2_score(yv, o.predict(Xv)), r2_score(yv, g.predict(Xv))
        ro_diff.append(rg - ro)
        print(f"  {y:<6}{ro:>9.4f}{rg:>9.4f}{rg-ro:>9.4f}")
    if ro_diff:
        print(f"  滚动窗口 XGB-OLS 平均提升: {np.mean(ro_diff):+.4f}  "
              f"胜率: {np.mean(np.array(ro_diff) > 0)*100:.0f}%")

    # 特征重要性 (GBDT, permutation 重要性更稳健)
    from sklearn.inspection import permutation_importance
    pi = permutation_importance(xg, Xte, yte, n_repeats=3, random_state=42, n_jobs=-1)
    imp = pd.Series(pi.importances_mean, index=Xtr.columns).sort_values(ascending=False)
    print("\nGBDT(XGB) 排列重要性 Top12 (基于测试集):")
    for k, v in imp.head(12).items():
        print(f"  {k:<16}{v:.4f}")
    return results, imp, ro_diff


if __name__ == "__main__":
    all_res = {}
    for c in ["bj", "sh"]:
        all_res[c] = run_city(c)
    print("\n" + "=" * 68)
    print("汇总: XGB vs OLS 样本外R2提升 (单次切分 / 滚动前向)")
    for c, (res, _, ro) in all_res.items():
        o = res["OLS"][1]["R2"]; x = res["XGB"][1]["R2"]
        ro_s = f"滚动均+{np.mean(ro):.4f} 胜率{np.mean(np.array(ro)>0)*100:.0f}%" if ro else "n/a"
        print(f"  {c.upper()}: 单次 OLS={o:.4f} XGB={x:.4f} | {ro_s}")
