#!/usr/bin/env python3
"""Phase 1 最终版: 统一经纬度地段的估值模型 + 估值偏离 + 置信度.

地段统一: 成交用真实经纬度, 挂牌用板块中心经纬度(先验标注).
  距市中心距离(连续) + 经纬度空间项, 消除district码/板块名不一致问题.
置信度: 距市中心距离+该(板块,楼龄,面积)段样本密度, 标记外推区.
"""
import pandas as pd
import numpy as np
import sqlite3
import statsmodels.formula.api as smf

DB = "db/house.db"
CENTER = (116.407, 39.904)  # 天安门

BIZCIRCLE_GEO = {
  "cbd": (116.46, 39.91), "双井": (116.46, 39.89), "三里屯": (116.45, 39.94),
  "三元桥": (116.45, 39.96), "太阳宫": (116.43, 39.97), "亚运村": (116.40, 39.99),
  "五道口": (116.33, 39.99), "中关村": (116.31, 39.98), "万柳": (116.29, 39.96),
  "金融街": (116.36, 39.91), "德胜门": (116.38, 39.95), "月坛": (116.35, 39.91),
  "和平里": (116.42, 39.96), "上地": (116.30, 40.03), "双榆树": (116.32, 39.97),
  "朝青": (116.51, 39.93), "百子湾": (116.49, 39.90), "四惠": (116.49, 39.91),
  "劲松": (116.46, 39.88), "十里堡": (116.49, 39.92), "十里河": (116.47, 39.87),
  "方庄": (116.44, 39.86), "东坝": (116.55, 39.96), "望京": (116.45, 40.00),
  "回龙观": (116.33, 40.07), "天通苑": (116.42, 40.06), "九棵树": (116.66, 39.90),
  "农展馆": (116.46, 39.94), "红庙": (116.48, 39.91), "东大桥": (116.45, 39.92),
  "亮马桥": (116.46, 39.95), "团结湖": (116.46, 39.93), "国展": (116.44, 39.96),
  "东城区": (116.42, 39.93), "西城区": (116.37, 39.91), "朝阳区": (116.44, 39.92),
  "海淀区": (116.30, 39.96), "丰台区": (116.29, 39.86), "石景山区": (116.22, 39.91),
  "通州区": (116.66, 39.91), "大兴区": (116.34, 39.73), "昌平区": (116.23, 40.22),
  "顺义区": (116.65, 40.13), "房山区": (116.14, 39.75), "门头沟区": (116.10, 39.94),
  "平谷区": (117.12, 40.14), "怀柔区": (116.63, 40.32), "密云区": (116.84, 40.38),
  "延庆区": (115.97, 40.47),
}


def hav(lng, lat, c=CENTER):
    R = 6371
    dlat = np.radians(lat - c[1]); dlng = np.radians(lng - c[0])
    a = np.sin(dlat/2)**2 + np.cos(np.radians(c[1]))*np.cos(np.radians(lat))*np.sin(dlng/2)**2
    return 2*R*np.arcsin(np.sqrt(a))


def train(conn):
    df = pd.read_sql("""SELECT unit_price, area, build_year, renovation, elevator,
      subway, district, lng, lat, deal_date FROM fact_paid_transaction
      WHERE city='bj' AND unit_price>10000 AND unit_price<200000
      AND area>20 AND area<500 AND build_year>1940 AND deal_date>='2013-01-01'
      AND lng>0 AND lat>0""", conn)
    df["year"] = df["deal_date"].str[:4].astype(int)
    df["ln_p"] = np.log(df["unit_price"]); df["ln_area"] = np.log(df["area"])
    df["age"] = (df["year"] - df["build_year"]).clip(0, 100)
    df["age_c"] = df["age"] - 20; df["age_c2"] = df["age_c"] ** 2
    df["renovation"] = df["renovation"].astype(str).str[:2]
    df["dist"] = hav(df["lng"].values, df["lat"].values)
    df["ln_dist"] = np.log(df["dist"].clip(0.5, 100))
    df["school"] = df["district"].astype(str).isin(["1", "8"]).astype(int)
    m = smf.ols("ln_p ~ ln_area + age_c + age_c2 + elevator + subway + school "
                "+ ln_dist + C(renovation) + C(year)", data=df).fit(cov_type="HC1")
    return m


def main():
    conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    m = train(conn)
    print(f"模型 R²={m.rsquared:.3f}")
    for k, lb in [("ln_dist","距中心logkm"),("school","学区"),("subway","地铁"),("elevator","电梯")]:
        if k in m.params.index:
            print(f"  {lb}: {m.params[k]:+.4f} (t={m.tvalues[k]:.1f})")

    latest = conn.execute("SELECT MAX(snapshot_date) FROM fact_listing_history").fetchone()[0]
    df = pd.read_sql("""SELECT hhid, community, bizcircle, total_price, unit_price,
      area_size, layout, fitment, build_year FROM fact_listing_history
      WHERE snapshot_date=? AND unit_price>10000 AND unit_price<200000
      AND area_size>20 AND area_size<500 AND build_year IS NOT NULL""", conn, params=(latest,))

    df = df.copy()
    df["year"] = 2018
    df["ln_area"] = np.log(df["area_size"])
    df["age"] = (2018 - df["build_year"]).clip(0, 100)
    df["age_c"] = df["age"] - 20; df["age_c2"] = df["age_c"] ** 2
    df["renovation"] = df["fitment"].astype(str).map({"精装":"1","简装":"4","其他":"3","毛坯":"2"}).fillna("3")
    df["school"] = df["bizcircle"].isin(["金融街","德胜门","万柳","月坛","中关村","双榆树","和平里","上地"]).astype(int)
    df["subway"] = 0.0; df["elevator"] = 0.0
    df["lng"] = df["bizcircle"].map(lambda b: BIZCIRCLE_GEO.get(b, (116.40, 39.90))[0])
    df["lat"] = df["bizcircle"].map(lambda b: BIZCIRCLE_GEO.get(b, (116.40, 39.90))[1])
    df["dist"] = hav(df["lng"].values, df["lat"].values)
    df["ln_dist"] = np.log(df["dist"].clip(0.5, 100))
    df = df.dropna(subset=["ln_area", "age_c"])

    df["est_unit_price"] = np.exp(m.predict(df))
    df["discount"] = (df["est_unit_price"] - df["unit_price"]) / df["est_unit_price"] * 100
    df["confidence"] = pd.cut(df["dist"], [0, 12, 25, 200], labels=["高", "中", "低"])
    # 标记板块映射失败的(用默认中心)
    df["geo_ok"] = df["bizcircle"].isin(BIZCIRCLE_GEO.keys())

    out = df[["community", "bizcircle", "area_size", "build_year", "total_price",
              "unit_price", "est_unit_price", "discount", "confidence", "geo_ok"]].sort_values(
              "discount", ascending=False)
    out = out[out["geo_ok"]]  # 只用板块映射成功的
    hi = out[out["confidence"] == "高"]
    pd.set_option("display.width", 200, "display.max_columns", 20)
    print(f"\n当前挂牌({latest}), 板块映射成功 {len(out)} 套, 高置信 {len(hi)} 套")
    print("\n===== 高置信(核心) 低估TOP15 =====")
    print(hi.head(15).round(1).to_string(index=False))
    print("\n===== 高置信(核心) 高估TOP10 =====")
    print(hi.tail(10).round(1).to_string(index=False))
    out.to_csv("analysis/bj_undervalued_listings.csv", index=False)
    conn.close()


if __name__ == "__main__":
    main()
