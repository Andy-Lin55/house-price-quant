#!/usr/bin/env python3
"""北京板块级学区梯队表 (257板块).

梯队基于北京学区知识(西城/海淀/东城核心学区板块), 用价格梯度验证.
⚠️ 板块级代理, 非对口学校精确, 需人工核查最新划片.
T1 顶级 / T2 优质 / T3 普通 / 无学区(远郊/非学区)
"""
import pandas as pd
import sqlite3

# ============ 北京板块级学区梯队(基于学区知识) ============
# T1 顶级学区(西城/海淀核心, 顶级小学+中学)
BJ_TIER1 = [
    "金融街", "德胜门", "月坛", "什刹海", "西长安街", "官园", "车公庄", "新街口",  # 西城顶级
    "万柳", "中关村", "双榆树", "知春路", "魏公村", "苏州桥", "紫竹桥",  # 海淀顶级
]
# T2 优质学区(西城/海淀/东城优质)
BJ_TIER2 = [
    "六铺炕", "地安门", "西单", "西四", "阜成门", "木樨地", "长椿街", "白纸坊",  # 西城优质
    "世纪城", "海淀其它", "芙蓉里", "马连洼", "圆明园", "颐和园", "上地", "西二旗",  # 海淀优质
    "东四", "东单", "灯市口", "朝阳门内", "建国门内", "金宝街", "崇文门", "交道口",  # 东城优质
    "和平里", "安定门", "东直门", "鼓楼大街",  # 东城优质
]
# T3 普通学区(城六区一般学区)
BJ_TIER3 = [
    "北太平庄", "牡丹园", "小西天", "学院路", "花园路", "安贞", "惠新西街", "亚运村",
    "望京", "太阳宫", "三元桥", "亮马桥", "农展馆", "国展", "工体", "三里屯",
    "广安门", "广渠门", "右安门内", "陶然亭", "天坛", "永定门", "宣武门",
    "五棵松", "万寿路", "公主坟", "军博", "甘家口", "白石桥", "二里庄",
    "太平桥", "西直门", "新街口", "北大地",
]


def build_mapping(conn):
    all_bc = pd.read_sql(
        "SELECT DISTINCT bizcircle FROM fact_paid_listing_monthly WHERE city='bj'",
        conn)["bizcircle"].dropna().tolist()
    rows = []
    for bc in all_bc:
        if bc in BJ_TIER1: tier = "T1"
        elif bc in BJ_TIER2: tier = "T2"
        elif bc in BJ_TIER3: tier = "T3"
        else: tier = "无"
        rows.append((bc, tier))
    return pd.DataFrame(rows, columns=["bizcircle", "school_tier"])


def main():
    conn = sqlite3.connect("db/house.db")
    conn.execute("""CREATE TABLE IF NOT EXISTS dim_bj_school_tier(
      bizcircle TEXT PRIMARY KEY, school_tier TEXT)""")
    mapping = build_mapping(conn)
    conn.execute("DELETE FROM dim_bj_school_tier")
    mapping.to_sql("dim_bj_school_tier", conn, if_exists="append", index=False)
    conn.commit()
    print("=== 北京板块级学区梯队表 ===")
    print(mapping["school_tier"].value_counts().to_string())
    print(f"总板块: {len(mapping)}")
    # 价格验证
    df = pd.read_sql("""SELECT bizcircle, unit_median FROM fact_paid_listing_monthly
      WHERE city='bj' AND unit_median>10000 AND unit_median<300000""", conn)
    df = df.merge(mapping, on="bizcircle")
    print("\n=== 各梯队价格(验证梯度) ===")
    print(df.groupby("school_tier")["unit_median"].agg(['count','median']).round(0).sort_values('median',ascending=False).to_string())
    conn.close()


if __name__ == "__main__":
    main()
