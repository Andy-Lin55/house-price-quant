#!/usr/bin/env python3
"""我爱我家(5i5j)单套房挂牌采集(移动版可爬, 字段最全).

优势(vs 安居客):
  - 移动版无反爬验证, 直接200
  - 详情页字段丰富: 单价/楼层/朝向/装修/楼型/商圈/环线/开发商/物业/建成年代
  - 有"发布"日期(可算挂牌时长)

产出: fact_5i5j_listing
"""
import re, time, random, sqlite3, json
from datetime import datetime
from pathlib import Path
import requests

DB = "db/house.db"
UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 14_0 like Mac OS X) "
      "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/14.0 Mobile/15E148 Safari/604.1")
TODAY = datetime.now().strftime("%Y-%m-%d")
PROG = Path("data/raw/5i5j_progress.json")


def get(url, delay=(1.5, 2.5)):
    time.sleep(random.uniform(*delay))
    for i in range(3):
        try:
            r = requests.get(url, headers={"User-Agent": UA, "Referer": "https://m.5i5j.com/"}, timeout=15)
            if r.status_code == 200 and len(r.text) > 5000:
                return r.text
        except Exception:
            pass
        time.sleep(3)
    return None


def parse_detail(html):
    d = {"fields": {}}
    # 结构化的 <li><span>key</span>value</li>
    for k, v in re.findall(r'<li[^>]*><span>([^<]+)</span>([^<]*)</li>', html):
        d["fields"][k.strip()] = v.strip()
    # 标题里的总价/户型/面积
    m = re.search(r'<title>([^<]+)', html)
    title = m.group(1) if m else ""
    d["title"] = title
    m = re.search(r'(\d+\.?\d*)\s*</span>\s*万', html) or re.search(r'>(\d+\.?\d*)\s*万<', html)
    d["total_price"] = m.group(1) if m else None
    m = re.search(r'(\d室\d厅)', html)
    d["layout"] = m.group(1) if m else None
    m = re.search(r'(\d+\.?\d*)\s*㎡', html)
    d["area"] = m.group(1) if m else None
    # 小区名(在标题或位置里)
    # 小区名从 title 首段取("XX二手房_...")
    mt = re.search(r'<title>([^_]+?)二手房', html)
    d["community"] = mt.group(1).strip() if mt else None
    return d


def num(v):
    try: return float(v) if v else None
    except: return None


def crawl(city, max_pages=100, start=1):
    conn = sqlite3.connect(DB, timeout=30)
    conn.execute("PRAGMA busy_timeout=30000")
    conn.execute("""CREATE TABLE IF NOT EXISTS fact_5i5j_listing(
      listing_id TEXT PRIMARY KEY, city TEXT, community TEXT, bizcircle TEXT,
      total_price REAL, unit_price REAL, area REAL, layout TEXT, orientation TEXT,
      floor TEXT, renovation TEXT, build_year REAL, building_type TEXT,
      property_type TEXT, publish_date TEXT, developer TEXT, property_mgmt TEXT,
      source TEXT, snapshot_date TEXT)""")
    prog = json.loads(PROG.read_text()) if PROG.exists() else {}
    pg = prog.get(city, start)
    n = 0
    for _ in range(max_pages):
        url = f"https://m.5i5j.com/{city}/ershoufang/n{pg}/" if pg > 1 else f"https://m.5i5j.com/{city}/ershoufang/"
        html = get(url)
        if not html:
            print(f"  {city} p{pg} 失败"); break
        ids = list(dict.fromkeys(re.findall(rf"/{city}/ershoufang/(\d+)\.html", html)))
        if not ids:
            print(f"  {city} p{pg} 无房源"); break
        print(f"  {city} p{pg}: {len(ids)}房源")
        for lid in ids:
            dh = get(f"https://m.5i5j.com/{city}/ershoufang/{lid}.html")
            if not dh: continue
            d = parse_detail(dh)
            f = d["fields"]
            for _retry in range(5):
              try:
                conn.execute("""INSERT OR REPLACE INTO fact_5i5j_listing
              (listing_id,city,community,bizcircle,total_price,unit_price,area,layout,
               orientation,floor,renovation,build_year,building_type,property_type,
               publish_date,developer,property_mgmt,source,snapshot_date)
              VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
              (lid, city, d.get("community"), f.get("商圈"),
               num(d.get("total_price")), num(f.get("单价","").replace("元/㎡","")),
               num(d.get("area")), d.get("layout"), f.get("朝向"), f.get("楼层"),
               f.get("装修"), None, f.get("楼型"), f.get("规划用途"),
               f.get("发布"), f.get("开发商"), f.get("物业"),
               f"5i5j_{TODAY[:7]}", TODAY))
                break
              except sqlite3.OperationalError:
                time.sleep(2)
            n += 1
        conn.commit()
        prog[city] = pg + 1
        PROG.parent.mkdir(parents=True, exist_ok=True)
        PROG.write_text(json.dumps(prog))
        pg += 1
    c = conn.execute("SELECT COUNT(*) FROM fact_5i5j_listing WHERE city=?", (city,)).fetchone()[0]
    print(f"  {city} 累计 {c} 条")
    conn.close()


if __name__ == "__main__":
    import sys
    cities = sys.argv[1].split(",") if len(sys.argv) > 1 else ["sh", "bj"]
    maxp = int(sys.argv[2]) if len(sys.argv) > 2 else 50
    for c in cities:
        print(f"===== 5i5j {c} =====")
        crawl(c, maxp)
