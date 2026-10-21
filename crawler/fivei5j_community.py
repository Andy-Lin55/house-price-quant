#!/usr/bin/env python3
"""我爱我家(5i5j)小区库采集: 补全小区覆盖.

价值:
  - 5i5j小区列表可遍历(上海/北京), 覆盖全
  - 小区页字段: 参考均价/近30日带看/建成年代/物业费
  - 带看量 = 独有的需求热度指标(安居客没有)

产出: dim_5i5j_community
"""
import re, time, random, sqlite3, json, sys
from datetime import datetime
from pathlib import Path
import requests

DB = "db/house.db"
UA = "Mozilla/5.0 (iPhone; CPU iPhone OS 14_0 like Mac OS X) AppleWebKit/605.1.15"
TODAY = datetime.now().strftime("%Y-%m-%d")
PROG = Path("data/raw/5i5j_xq_progress.json")


def get(url, delay=(1.2, 2.0)):
    time.sleep(random.uniform(*delay))
    for _ in range(3):
        try:
            r = requests.get(url, headers={"User-Agent": UA, "Referer": "https://m.5i5j.com/"}, timeout=15)
            if r.status_code == 200 and len(r.text) > 5000:
                return r.text
        except Exception:
            pass
        time.sleep(3)
    return None


def parse_comm(html):
    d = {}
    m = re.search(r'<title>([^<]+)', html)
    t = m.group(1) if m else ""
    # 标题: "上海XX小区-XX小区二手房房价走势-租房价格-我爱我家"
    mc = re.search(r'上海(.+?)小区-', t) or re.search(r'北京(.+?)小区-', t)
    d["community"] = mc.group(1) + "小区" if mc and not mc.group(1).endswith("小区") else (mc.group(1) if mc else None)
    m = re.search(r'参考均价(\d+)', html); d["ref_price"] = int(m.group(1)) if m else None
    m = re.search(r'近30日带看(\d+)', html); d["view_30d"] = int(m.group(1)) if m else None
    m = re.search(r'建成年代：<span>\s*([\d\-]+)', html); d["build_range"] = m.group(1) if m else None
    m = re.search(r'位于([^,，<]{2,12})', html); d["bizcircle"] = m.group(1) if m else None
    return d


def crawl(city, max_pages=500, start=1):
    conn = sqlite3.connect(DB, timeout=30)
    conn.execute("PRAGMA busy_timeout=30000")
    conn.execute("""CREATE TABLE IF NOT EXISTS dim_5i5j_community(
      city TEXT, xq_id TEXT, community TEXT, bizcircle TEXT, ref_price REAL,
      view_30d INTEGER, build_range TEXT, snapshot_date TEXT, PRIMARY KEY(city, xq_id))""")
    prog = json.loads(PROG.read_text()) if PROG.exists() else {}
    pg = prog.get(city, start)
    n = 0
    while pg <= max_pages:
        url = f"https://m.5i5j.com/{city}/xiaoqu/n{pg}/" if pg > 1 else f"https://m.5i5j.com/{city}/xiaoqu/"
        html = get(url)
        if not html:
            print(f"  {city} p{pg} 失败"); break
        ids = list(dict.fromkeys(re.findall(rf"/{city}/xiaoqu/(\d+)\.html", html)))
        if not ids:
            print(f"  {city} p{pg} 无小区"); break
        for xid in ids:
            dh = get(f"https://m.5i5j.com/{city}/xiaoqu/{xid}.html")
            if not dh: continue
            d = parse_comm(dh)
            if not d.get("community"): continue
            conn.execute("""INSERT OR REPLACE INTO dim_5i5j_community
              (city,xq_id,community,bizcircle,ref_price,view_30d,build_range,snapshot_date)
              VALUES(?,?,?,?,?,?,?,?)""",
              (city,xid,d["community"],d.get("bizcircle"),d.get("ref_price"),
               d.get("view_30d"),d.get("build_range"),TODAY))
            n += 1
        conn.commit()
        prog[city] = pg + 1
        PROG.parent.mkdir(parents=True, exist_ok=True)
        PROG.write_text(json.dumps(prog))
        if pg % 20 == 0:
            print(f"  {city} p{pg}: 累计{n}个小区")
        pg += 1
    c = conn.execute("SELECT COUNT(*) FROM dim_5i5j_community WHERE city=?", (city,)).fetchone()[0]
    print(f"  {city} 小区库: {c}")
    conn.close()


if __name__ == "__main__":
    cities = sys.argv[1].split(",") if len(sys.argv) > 1 else ["sh"]
    maxp = int(sys.argv[2]) if len(sys.argv) > 2 else 500
    for c in cities:
        crawl(c, maxp)
