#!/usr/bin/env python3
"""小区级 Hedonic 特征价格归因 (任务B).

模型: ln(unit_price) = β0 + β1·ln(area) + β2·age + β3·age² + 楼层/朝向/装修/
      地铁/电梯 + C(district) + C(year) + ε
"""
import pandas as pd
import numpy as np
import sqlite3
import statsmodels.formula.api as smf

DB = "db/house.db"


def load_bj(conn):
    df = pd.read_sql("""
      SELECT unit_price, area, build_year, renovation, subway, elevator,
             district, deal_date, followers FROM fact_paid_transaction
      WHERE city='bj' AND unit_price>10000 AND unit_price<200000
        AND area>20 AND area<500 AND build_year>1940 AND build_year<=2018
    """, conn)
    df["year"] = df["deal_date"].str[:4]
    # 主力期 2012-2017(数据厚)
    df = df[df["year"].isin(["2012", "2013", "2014", "2015", "2016", "2017"])]
    return df


def load_sh(conn):
    df = pd.read_sql("""
      SELECT unit_price, area, build_year, renovation, elevator, district, deal_date
      FROM fact_paid_transaction
      WHERE city='sh' AND unit_price>10000 AND unit_price<200000
        AND area>20 AND area<500 AND build_year>1940
    """, conn)
    df["year"] = df["deal_date"].str[:4]
    df = df[df["year"].isin(["2018", "2019", "2020", "2021", "2022"])]
    return df


def prep(df, ref_year):
    df = df.copy()
    df["ln_p"] = np.log(df["unit_price"])
    df["ln_area"] = np.log(df["area"])
    df["age"] = df["deal_date"].str[:4].astype(int) - df["build_year"]
    df["age"] = df["age"].clip(0, 100)
    df["age2"] = df["age"] ** 2
    if "subway" in df.columns:
        df["subway"] = pd.to_numeric(df["subway"], errors="coerce").fillna(0)
    else:
        df["subway"] = 0.0
    if "elevator" in df.columns:
        df["elevator"] = pd.to_numeric(df["elevator"], errors="coerce").fillna(0)
    else:
        df["elevator"] = 0.0
    df["renovation"] = df["renovation"].astype(str).str[:2]
    return df


def run(df, city, extra=""):
    f = ("ln_p ~ ln_area + age + age2 + subway + elevator "
         "+ C(renovation) + C(district) + C(year)" + extra)
    m = smf.ols(f, data=df).fit(cov_type="HC1")
    return m


def top_districts(m, n=8):
    """提取区域固定效应并排名."""
    coefs = []
    for name, val in m.params.items():
        if name.startswith("C(district)"):
            d = name.split("[T.")[1].rstrip("]")
            coefs.append((d, val, m.bse[name]))
    df = pd.DataFrame(coefs, columns=["district", "coef", "se"])
    df["premium_pct"] = (np.exp(df["coef"]) - 1) * 100
    return df.sort_values("coef", ascending=False).head(n), \
           df.sort_values("coef").head(n)


def main():
    conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    out = []
    for city, loader, name in [("bj", load_bj, "北京"), ("sh", load_sh, "上海")]:
        df = prep(loader(conn), None)
        m = run(df, city)
        out.append(f"\n{'='*55}\n## {name} Hedonic归因 (N={len(df):,}, R²={m.rsquared:.3f})\n")
        # 核心连续变量
        key = ["ln_area", "age", "age2", "subway", "elevator"]
        rows = []
        for k in key:
            if k in m.params.index:
                rows.append({"变量": k, "系数": round(m.params[k], 4),
                             "稳健SE": round(m.bse[k], 4),
                             "t": round(m.tvalues[k], 1),
                             "含义": ""})
        out.append(pd.DataFrame(rows).to_string(index=False))
        top, bot = top_districts(m)
        out.append(f"\n区域溢价 TOP5(控制其他后, 相对基准区):")
        out.append(top.head(5)[["district", "premium_pct"]].round(1).to_string(index=False))
        out.append(f"\n区域折价 TOP5:")
        out.append(bot.head(5)[["district", "premium_pct"]].round(1).to_string(index=False))
    print("\n".join(out))
    conn.close()


if __name__ == "__main__":
    main()
