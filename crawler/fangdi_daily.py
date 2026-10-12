#!/usr/bin/env python3
"""上海"网上房地产"(fangdi.com.cn)官方二手房数据采集器.

数据(官方网签口径, 权威):
  - 每日成交: 成交套数/面积/金额, 分环区(内环/内外环/外环)
  - 区级挂牌: 各区二手房挂牌套数排行
  - 一手房成交: 各区销售排行(新房供给)

关键约束(已实测):
  - curl 被 WAF 拦(412), 必须 Playwright 真实浏览器
  - 走势图API固定只返回近15天, 日期参数无效 -> 历史不可回溯, 只能每日积累
  - 每日6:00更新昨日数据

幂等: 按 (deal_date, zone) 主键, INSERT OR REPLACE.
建议: 每日 cron / GitHub Actions 运行, 积累时间序列.
"""
import json
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path

DB = "db/house.db"
RAW = Path("data/raw/sh")
RAW.mkdir(parents=True, exist_ok=True)

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
      "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")


def norm_date(d):
    """fangdi的deal_date是dict或字符串, 统一为 YYYY-MM-DD."""
    if isinstance(d, dict):
        # {'date':26,'month':8,'year':126,...} year=126 -> 2026
        y = 1900 + d.get("year", 0)
        m = d.get("month", 0) + 1
        dd = d.get("date", 1)
        return f"{y:04d}-{m:02d}-{dd:02d}"
    s = str(d)
    # 处理 "09.28" 或 "2024-09-28"
    if len(s) == 5 and "." in s:
        y = datetime.now().year
        mm, dd = s.split(".")
        return f"{y:04d}-{mm}-{dd}"
    return s[:10]


def fetch_trend(page):
    """一次页面加载, 同时捕获 成交套数(count) + 成交金额(price) 两个API."""
    captured = {"count": None, "price": None}

    def on_resp(r):
        try:
            if "getHousePriceImgCount" in r.url:
                captured["count"] = r.json()
            elif "getHousePriceImg.action" in r.url:
                captured["price"] = r.json()
        except Exception:
            pass
    page.on("response", on_resp)
    page.goto("https://www.fangdi.com.cn/trade/trade_trend.html", timeout=20000)
    page.wait_for_timeout(6000)
    return captured["count"], captured["price"]


def fetch_statistics(page):
    """抓交易统计页: 各区二手房挂牌排行 + 一手房销售排行(文本解析)."""
    page.goto("https://www.fangdi.com.cn/trade/trade.html", timeout=20000)
    page.wait_for_timeout(3000)
    return page.inner_text("body")


def parse_count(data):
    """成交套数走势 -> [{deal_date, zone, count, area, sum}]."""
    rows = []
    for r in (data or {}).get("HousePriceImg", []):
        rows.append({
            "deal_date": norm_date(r.get("stadate")),
            "zone": r.get("zonename"),
            "deal_count": r.get("selled_count"),
            "deal_area": r.get("selled_area"),
            "deal_sum": r.get("selled_sum"),
        })
    return rows


def parse_price(data):
    """成交金额/均价走势 -> [{deal_date, zone, sign_num, sign_area, sign_sum}]."""
    rows = []
    for r in (data or {}).get("HousePriceImg", []):
        num = r.get("all_sign_num") or 0
        area = r.get("all_sign_area") or 0
        total = r.get("all_sign_sum") or 0
        rows.append({
            "deal_date": norm_date(r.get("deal_date")),
            "zone": r.get("zonename"),
            "sign_num": num,
            "sign_area": area,
            "sign_sum": total,
            "avg_price": round(total / area, 0) if area else None,
        })
    return rows


def parse_listing_rank(text):
    """从交易统计页文本解析各区二手房挂牌排行(出售)."""
    import re
    rows = []
    m = re.search(r"各区二手房出售挂牌排行(.+?)各区二手房出租挂牌排行",
                  text, re.S)
    if not m:
        m = re.search(r"各区二手房出售挂牌排行(.+?)更多", text, re.S)
    if m:
        seg = m.group(1)
        # 形如 "浦东新区769套" 或 "浦东新区\n769套"
        for region, cnt in re.findall(r"([一-龥]{2,}区)\s*(\d+)套", seg):
            rows.append({"region": region, "listing_count": int(cnt)})
    return rows


def main():
    from playwright.sync_api import sync_playwright
    today = datetime.now().strftime("%Y-%m-%d")
    conn = sqlite3.connect(DB)
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS fact_sh_daily_deal(
      deal_date TEXT, zone TEXT, deal_count INTEGER, deal_area REAL,
      deal_sum REAL, crawl_date TEXT, PRIMARY KEY(deal_date, zone));
    CREATE TABLE IF NOT EXISTS fact_sh_daily_sign(
      deal_date TEXT, zone TEXT, sign_num INTEGER, sign_area REAL,
      sign_sum REAL, avg_price REAL, crawl_date TEXT, PRIMARY KEY(deal_date, zone));
    CREATE TABLE IF NOT EXISTS fact_sh_listing_rank(
      crawl_date TEXT, region TEXT, listing_count INTEGER,
      PRIMARY KEY(crawl_date, region));
    """)

    with sync_playwright() as p:
        b = p.chromium.launch(headless=True,
                              args=["--disable-blink-features=AutomationControlled"])
        ctx = b.new_context(user_agent=UA, locale="zh-CN")
        page = ctx.new_page()

        count_d, price_d = fetch_trend(page)
        stat_text = fetch_statistics(page)
        b.close()

    # 存原始
    (RAW / f"fangdi_{today}.json").write_text(json.dumps(
        {"count": count_d, "price": price_d, "stat_text": stat_text},
        ensure_ascii=False))

    # 入库
    cnt = parse_count(count_d)
    prc = parse_price(price_d)
    rank = parse_listing_rank(stat_text)

    for r in cnt:
        conn.execute("""INSERT OR REPLACE INTO fact_sh_daily_deal
          (deal_date,zone,deal_count,deal_area,deal_sum,crawl_date)
          VALUES(?,?,?,?,?,?)""",
          (r["deal_date"], r["zone"], r["deal_count"], r["deal_area"],
           r["deal_sum"], today))
    for r in prc:
        conn.execute("""INSERT OR REPLACE INTO fact_sh_daily_sign
          (deal_date,zone,sign_num,sign_area,sign_sum,avg_price,crawl_date)
          VALUES(?,?,?,?,?,?,?)""",
          (r["deal_date"], r["zone"], r["sign_num"], r["sign_area"],
           r["sign_sum"], r["avg_price"], today))
    for r in rank:
        conn.execute("""INSERT OR REPLACE INTO fact_sh_listing_rank
          (crawl_date,region,listing_count) VALUES(?,?,?)""",
          (today, r["region"], r["listing_count"]))
    conn.commit()

    print(f"===== fangdi 上海采集 {today} =====")
    print(f"成交套数走势: {len(cnt)} 行 (近15天分环区)")
    print(f"成交均价走势: {len(prc)} 行")
    print(f"区级挂牌排行: {len(rank)} 个区")
    # 汇总昨日成交
    if cnt:
        dates = sorted(set(r["deal_date"] for r in cnt))
        latest = dates[-1]
        tot = sum(r["deal_count"] or 0 for r in cnt if r["deal_date"] == latest)
        print(f"最新成交日 {latest}: 全市成交 {tot} 套")
    if rank:
        top3 = sorted(rank, key=lambda x: -x["listing_count"])[:3]
        print("挂牌量TOP3:", ", ".join(f"{r['region']}{r['listing_count']}" for r in top3))

    # 导出增量CSV(供git提交回传, 因db不入git)
    import csv
    exp = Path("data/processed/fangdi")
    exp.mkdir(parents=True, exist_ok=True)
    def dump(name, rows, cols):
        if not rows:
            return
        with open(exp / f"{today}_{name}.csv", "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=cols)
            w.writeheader()
            for r in rows:
                w.writerow({c: r.get(c) for c in cols})
    dump("deal", cnt, ["deal_date", "zone", "deal_count", "deal_area", "deal_sum"])
    dump("sign", prc, ["deal_date", "zone", "sign_num", "sign_area", "sign_sum", "avg_price"])
    dump("listing_rank", rank, ["region", "listing_count"])
    print(f"增量CSV已导出到 {exp}")
    conn.close()


if __name__ == "__main__":
    main()
