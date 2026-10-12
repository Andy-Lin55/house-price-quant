#!/usr/bin/env python3
"""安居客上海小区级历史房价采集器 (xq_id 遍历版).

核心发现(已实测):
  - mobile.anjuke.com/fangjia/shanghai/xq{id}/ requests 直连200无验证码
  - xq_id 连续整数, 小ID段(1-40)上海住宅小区命中率~65%, 含近3年月度价
  - 比挂牌详情页(被拦)更优: 直接遍历xq_id, 无需挂牌, 无风控

产出:
  fact_sh_community_price(xq_id, year, month, avg_price, mom_pct, community)
  dim_sh_community(xq_id, community, latest_price, month_count)

策略: 按ID段顺序遍历, 断点续传(meta表记录进度), 随机延时防限流.
"""
import re
import time
import random
import sqlite3
import sys
from datetime import datetime

import requests

DB = "db/house.db"
UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 14_0 like Mac OS X) "
      "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/14.0 Mobile/15E148 Safari/604.1")
S = requests.Session()
S.headers.update({"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9"})
TODAY = datetime.now().strftime("%Y-%m-%d")

# 小区名后缀(用于从文本提取真实小区名)
SUFFIX = r"(?:小区|花园|苑|公寓|城|府|馆|庭|新村|别墅|大楼|大厦|里|坊|弄|湾|邸|庄|园|广场|中心|名邸|豪庭|雅居|首府|国际|公馆)"


def clean_name(name):
    """清洗小区名: 去掉'历史房价走势图/二手房/租房'等后缀."""
    if not name:
        return None
    name = re.sub(r"(历史房价|房价|走势图|二手房|租房|新房|出售|出租|价格)+$", "", name)
    name = name.strip("-_ ，,")
    return name if len(name) >= 2 else None


def parse_trend(html):
    """小区走势页 -> (小区名, [(year,month,price,mom)])."""
    text = re.sub(r"<[^>]+>", " ", html)
    text = re.sub(r"\s+", " ", text)
    name = None
    # 优先从 "XX历史房价" 提取(去掉后缀)
    m = re.search(r"([一-龥A-Za-z0-9·\-()（）]{2,30}?" + SUFFIX + r")\s*历史房价", text)
    if m:
        name = clean_name(m.group(1))
    if not name:
        m = re.search(r"([一-龥A-Za-z0-9·\-()（）]{2,30}?)\s*历史房价", text)
        if m:
            name = clean_name(m.group(1))
    if not name:
        m = re.search(r"<title>([^<|]+)", html)
        if m:
            name = clean_name(re.split(r"[-_,，]", m.group(1))[0])
    recs = re.findall(r"(\d{4})年(\d{1,2})月房价\s*([\d-]+)元/㎡\s*([\d.-]+)%", text)
    out = []
    for y, mo, p, c in recs:
        if p == "-":
            continue
        try:
            out.append((int(y), int(mo), float(p), float(c)))
        except ValueError:
            pass
    return name, out


def init_db(conn):
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS dim_sh_community(
      xq_id TEXT PRIMARY KEY, community TEXT, bizcircle TEXT, district TEXT,
      latest_price REAL, month_count INTEGER, first_seen TEXT, last_seen TEXT);
    CREATE TABLE IF NOT EXISTS fact_sh_community_price(
      xq_id TEXT, year INTEGER, month INTEGER, avg_price REAL, mom_pct REAL,
      community TEXT, crawl_date TEXT, PRIMARY KEY(xq_id, year, month));
    CREATE TABLE IF NOT EXISTS meta_xq_progress(
      id INTEGER PRIMARY KEY CHECK(id=1), last_xq_id INTEGER, updated TEXT);
    """)


def get_progress(conn):
    r = conn.execute("SELECT last_xq_id FROM meta_xq_progress WHERE id=1").fetchone()
    return r[0] if r else 0


def set_progress(conn, xid):
    conn.execute("""INSERT INTO meta_xq_progress(id,last_xq_id,updated) VALUES(1,?,?)
      ON CONFLICT(id) DO UPDATE SET last_xq_id=excluded.last_xq_id, updated=excluded.updated""",
      (xid, TODAY))
    conn.commit()


def crawl_range(conn, start, end, delay=(1.0, 2.0)):
    n_hit = n_price = 0
    for xid in range(start, end + 1):
        try:
            r = S.get(f"https://mobile.anjuke.com/fangjia/shanghai/xq{xid}/",
                      timeout=10)
            if "captcha" in r.url or "geetest" in r.url:
                print(f"  ⚠️ xq{xid} 触发验证码, 暂停60s")
                time.sleep(60)
                continue
            name, recs = parse_trend(r.text)
            if recs:
                n_hit += 1
                latest = recs[0][2]
                for y, mo, p, c in recs:
                    conn.execute("""
                      INSERT OR REPLACE INTO fact_sh_community_price
                      (xq_id,year,month,avg_price,mom_pct,community,crawl_date)
                      VALUES(?,?,?,?,?,?,?)""",
                      (str(xid), y, mo, p, c, name, TODAY))
                    n_price += 1
                conn.execute("""
                  INSERT INTO dim_sh_community(xq_id,community,latest_price,month_count,first_seen,last_seen)
                  VALUES(?,?,?,?,?,?)
                  ON CONFLICT(xq_id) DO UPDATE SET community=COALESCE(excluded.community,community),
                    latest_price=excluded.latest_price, month_count=excluded.month_count, last_seen=excluded.last_seen""",
                  (str(xid), name, latest, len(recs), TODAY, TODAY))
        except Exception:
            pass
        if xid % 25 == 0:
            set_progress(conn, xid)
            print(f"  进度 xq{xid}: 命中{n_hit} 价格{n_price}条")
        time.sleep(random.uniform(*delay))
    set_progress(conn, end)
    return n_hit, n_price


def main():
    start = int(sys.argv[1]) if len(sys.argv) > 1 else None
    end = int(sys.argv[2]) if len(sys.argv) > 2 else None
    conn = sqlite3.connect(DB)
    init_db(conn)
    # 默认从断点开始
    if start is None:
        start = get_progress(conn) + 1
    if end is None:
        end = start + 50
    print(f"===== 安居客上海小区历史价 xq{start}-{end} ({TODAY}) =====")
    n_hit, n_price = crawl_range(conn, start, end)
    c1 = conn.execute("SELECT COUNT(*) FROM dim_sh_community").fetchone()[0]
    c2 = conn.execute("SELECT COUNT(*) FROM fact_sh_community_price").fetchone()[0]
    print(f"\n本次: 命中小区{n_hit} 历史价{n_price}条")
    print(f"累计: 小区{c1} | 历史价{c2}条")
    conn.close()


if __name__ == "__main__":
    main()
