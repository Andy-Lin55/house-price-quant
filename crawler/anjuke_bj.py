#!/usr/bin/env python3
"""北京安居客小区级房价采集器 (低速率版).

通道(已实测):
  挂牌列表/详情 m.anjuke.com/bj/... (低频200) -> 提取 community/{id} 小区ID+名
  小区走势 fangjia/beijing/xq{id}/ (低频200, 高频限流) -> 2024-2026月度价
策略: 按16区板块遍历挂牌->详情页建小区ID库 -> 低频抓走势页历史价
关键: 慢速(3-5秒/请求)+断点续传, 避免触发限流.
"""
import re
import time
import random
import sqlite3
import sys
import json
from datetime import datetime
from pathlib import Path

import requests

DB = "db/house.db"
UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 14_0 like Mac OS X) "
      "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/14.0 Mobile/15E148 Safari/604.1")
S = requests.Session()
S.headers.update({"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9"})
TODAY = datetime.now().strftime("%Y-%m-%d")
PROGRESS = Path("data/raw/bj/.anjuke_progress.json")

# 北京16区板块slug
DISTRICTS = ["chaoyang", "haidian", "dongchenga", "xicheng", "fengtai",
             "shijingshan", "tongzhou", "daxing", "changping", "shunyi",
             "fangshan", "mentougou", "huairou", "pinggu", "miyun", "yanqing"]


def get(url, delay=(3, 5)):
    time.sleep(random.uniform(*delay))
    for i in range(3):
        try:
            r = S.get(url, timeout=15)
            # 只在重定向到captcha或页面顶部明确antibot拦截页才算限流
            blocked = ("captcha" in r.url or "geetest" in r.url or
                       "antibot" in r.text[:500])
            if r.status_code == 200 and not blocked:
                return r.text
            if blocked:
                print(f"    ⚠️ 限流, 休息30s")
                time.sleep(30)
        except Exception:
            pass
        time.sleep(5 * (i + 1))
    return None


def parse_listing_ids(html):
    return list(dict.fromkeys(re.findall(r"/bj/sale/(S\d+)/", html)))


def parse_detail(html):
    d = {}
    m = re.search(r"/bj/community/(\d+)/", html)
    d["community_id"] = m.group(1) if m else None
    m = re.search(r"([一-龥]{2,}(?:小区|花园|苑|公寓|城|府|新村|大院|家园|别墅|国际|观|湾))", html)
    d["community"] = m.group(1) if m else None
    return d


def parse_trend(html):
    text = re.sub(r"<[^>]+>", " ", html)
    text = re.sub(r"\s+", " ", text)
    m = re.search(r"([一-龥]{2,}(?:小区|花园|苑|公寓|城|府|新村|大院|家园|别墅))历史房价", text)
    name = m.group(1) if m else None
    recs = re.findall(r"(\d{4})年(\d{1,2})月房价\s*([\d-]+)元/㎡", text)
    out = []
    for y, mo, p in recs:
        if p != "-":
            try:
                out.append((int(y), int(mo), float(p)))
            except ValueError:
                pass
    return name, out


def init_db(conn):
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS dim_bj_community(
      xq_id TEXT PRIMARY KEY, community TEXT, district TEXT,
      latest_price REAL, month_count INTEGER, first_seen TEXT, last_seen TEXT);
    CREATE TABLE IF NOT EXISTS fact_bj_community_price(
      xq_id TEXT, year INTEGER, month INTEGER, avg_price REAL,
      community TEXT, crawl_date TEXT, PRIMARY KEY(xq_id, year, month));
    """)


def load_progress():
    if PROGRESS.exists():
        return json.loads(PROGRESS.read_text())
    return {"district_idx": 0, "page": 1, "trend_idx": 0}


def save_progress(p):
    PROGRESS.parent.mkdir(parents=True, exist_ok=True)
    PROGRESS.write_text(json.dumps(p))


def crawl_ids(conn, max_pages_per_district):
    """按区遍历挂牌->详情, 建小区ID库."""
    prog = load_progress()
    n_new = 0
    for di in range(prog["district_idx"], len(DISTRICTS)):
        slug = DISTRICTS[di]
        for pg in range(1, max_pages_per_district + 1):
            url = f"https://m.anjuke.com/bj/sale/{slug}/p{pg}/"
            html = get(url)
            if not html:
                break
            lids = parse_listing_ids(html)
            if not lids:
                break
            # 每个列表页只取前5个详情(控制速率)
            for lid in lids[:5]:
                dh = get(f"https://m.anjuke.com/bj/sale/{lid}/")
                if not dh:
                    continue
                d = parse_detail(dh)
                if d.get("community_id"):
                    conn.execute("""
                      INSERT INTO dim_bj_community(xq_id, community, district, first_seen, last_seen)
                      VALUES(?,?,?,?,?)
                      ON CONFLICT(xq_id) DO UPDATE SET last_seen=excluded.last_seen,
                        community=COALESCE(excluded.community, community)""",
                      (d["community_id"], d.get("community"), slug, TODAY, TODAY))
                    n_new += 1
            conn.commit()
            print(f"  [{slug}] p{pg}: ID库累计 {n_new}")
        prog = {"district_idx": di + 1, "page": 1, "trend_idx": 0}
        save_progress(prog)
    return n_new


def crawl_trends(conn, limit=None):
    """对小区ID库, 低频抓走势页历史价."""
    xids = [r[0] for r in conn.execute("SELECT xq_id FROM dim_bj_community").fetchall()]
    if limit:
        xids = xids[:limit]
    print(f"小区ID库 {len(xids)} 个, 抓走势历史价")
    n = 0
    for i, xid in enumerate(xids):
        html = get(f"https://mobile.anjuke.com/fangjia/beijing/xq{xid}/", delay=(3, 6))
        if not html:
            continue
        name, recs = parse_trend(html)
        if name:
            conn.execute("UPDATE dim_bj_community SET community=? WHERE xq_id=?",
                         (name, xid))
        for y, mo, p in recs:
            conn.execute("""
              INSERT OR REPLACE INTO fact_bj_community_price
              (xq_id,year,month,avg_price,community,crawl_date) VALUES(?,?,?,?,?,?)""",
              (xid, y, mo, p, name, TODAY))
            n += 1
        if recs:
            conn.execute("UPDATE dim_bj_community SET latest_price=?, month_count=? WHERE xq_id=?",
                         (recs[0][2], len(recs), xid))
        conn.commit()
        if (i + 1) % 10 == 0:
            print(f"  走势进度 {i+1}/{len(xids)}: 历史价 {n} 条")
    return n


def main():
    max_pages = int(sys.argv[1]) if len(sys.argv) > 1 else 2
    trend_limit = int(sys.argv[2]) if len(sys.argv) > 2 and sys.argv[2] != "all" else None
    conn = sqlite3.connect(DB)
    init_db(conn)
    print(f"===== 北京安居客采集 {TODAY} =====")
    n_new = crawl_ids(conn, max_pages)
    print(f"小区ID库新增/更新 {n_new}")
    n_price = crawl_trends(conn, trend_limit)
    print(f"历史价入库 {n_price} 条")
    c1 = conn.execute("SELECT COUNT(*) FROM dim_bj_community").fetchone()[0]
    c2 = conn.execute("SELECT COUNT(*) FROM fact_bj_community_price").fetchone()[0]
    c3 = conn.execute("SELECT COUNT(DISTINCT xq_id) FROM fact_bj_community_price").fetchone()[0]
    print(f"\n累计: 北京小区{c1} | 历史价{c2}条({c3}个小区)")
    conn.close()


if __name__ == "__main__":
    main()
