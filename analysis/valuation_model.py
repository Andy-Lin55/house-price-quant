#!/usr/bin/env python3
"""Phase 1: 房产估值模型 + 估值偏离 (按方法论重构).

方法论核心: 不做因子选股, 做"单套房合理估值 + 估值偏离".
  估值模型: ln(单价) ~ 房龄+学区+电梯+地铁+面积+装修+地段fixed+时间fixed
  估值偏离: Discount = (模型估值 - 挂牌价) / 模型估值 -> 找低估房源
  置信度: 估值置信区间宽度(样本稀疏处不准)
产出: 房源评分表 (房源|挂牌价|模型估值|估值偏离|置信度)
"""
import pandas as pd
import numpy as np
import sqlite3
import statsmodels.formula.api as smf

DB = "db/house.db"


# 学区商圈(控制区+年份验证过显著)
BJ_SCHOOL = ["金融街", "德胜门", "万柳", "月坛", "中关村", "双榆树", "和平里", "上地"]
SH_SCHOOL = ["衡山路", "联洋", "静安寺", "徐家汇", "建国西路", "新天地", "淮海中路", "南京西路"]


def load_train(conn, city):
    """训练集: 链家成交明细(真实成交价), 关联挂牌面板的bizcircle得学区."""
    if city == "bj":
        df = pd.read_sql("""SELECT unit_price, area, build_year, renovation, elevator,
          subway, district, community_id, deal_date FROM fact_paid_transaction
          WHERE city='bj' AND unit_price>10000 AND unit_price<200000
          AND area>20 AND area<500 AND build_year>1940""", conn)
        # 北京无bizcircle, 学区用district代理(海淀/西城/东城=学区强区)
        df["bizcircle"] = df["district"]
    else:
        df = pd.read_sql("""SELECT t.unit_price, t.area, t.build_year, t.renovation,
          t.elevator, t.district, t.deal_date, l.bizcircle
          FROM fact_paid_transaction t
          LEFT JOIN (SELECT DISTINCT community, bizcircle FROM fact_paid_listing_monthly
                     WHERE city='sh') l ON t.community = l.community
          WHERE t.city='sh' AND t.unit_price>10000 AND t.unit_price<200000
          AND t.area>20 AND t.area<500 AND t.build_year>1940""", conn)
        df["subway"] = 0.0
    return df


def prep(df, city, school_list):
    df = df.copy()
    df["year"] = df["deal_date"].str[:4].astype(int)
    df["ln_p"] = np.log(df["unit_price"])
    df["ln_area"] = np.log(df["area"])
    df["age"] = (df["year"] - df["build_year"]).clip(0, 100)
    df["age_c"] = df["age"] - 20  # 中心化(参考20年)
    df["age_c2"] = df["age_c"] ** 2
    df["renovation"] = df["renovation"].astype(str).str[:2]
    if city == "bj":
        # 北京学区: district级(海淀/西城/东城为学区强区, 链家district码需映射)
        # district码: 10朝阳/1东西城/8海淀(按价格推断). 学区强区=1(东西城)+8(海淀)
        df["school"] = df["district"].astype(str).isin(["1", "8"]).astype(int)
    else:
        df["school"] = df["bizcircle"].isin(school_list).fillna(False).astype(int)
    if "subway" not in df.columns:
        df["subway"] = 0.0
    return df


def train_model(conn, city, school_list):
    df = prep(load_train(conn, city), city, school_list)
    # 主力期样本(数据厚)
    yrs = ["2015","2016","2017","2018","2019","2020","2021","2022"] if city=="sh" else ["2013","2014","2015","2016","2017"]
    df = df[df["year"].astype(str).isin(yrs)]
    f = "ln_p ~ ln_area + age_c + age_c2 + elevator + subway + school + C(renovation) + C(district) + C(year)"
    m = smf.ols(f, data=df).fit(cov_type="HC1")
    return m, df


def main():
    conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    print("="*70)
    print("Phase 1: 房产估值模型 (OLS Hedonic)")
    print("="*70)
    models = {}
    for city, nm, sl in [("bj", "北京", BJ_SCHOOL), ("sh", "上海", SH_SCHOOL)]:
        m, df = train_model(conn, city, sl)
        models[city] = m
        print(f"\n【{nm}】估值模型 N={int(m.nobs)}, R²={m.rsquared:.3f}")
        print("  核心系数(对数, 换算%=(exp(β)-1)*100):")
        for k, label in [("age_c","房龄/年"),("elevator","电梯"),("subway","地铁"),
                         ("school","学区"),("ln_area","面积弹性")]:
            if k in m.params.index:
                pct = (np.exp(m.params[k])-1)*100 if k!="ln_area" else m.params[k]
                print(f"    {label}: β={m.params[k]:+.4f} → {pct:+.1f}% (t={m.tvalues[k]:.1f})")
    conn.close()
    return models


if __name__ == "__main__":
    main()
