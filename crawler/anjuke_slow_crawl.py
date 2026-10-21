#!/usr/bin/env python3
"""京沪安居客单套房慢爬(2024-2026当前挂牌, 断点续传, 低速避限流).

安居客只提供当前挂牌. 高频会被限(302). 策略:
  - 慢速: 每次请求间隔 4-8秒, 每N条长休息
  - 断点续传: 记录已爬页码到 progress 文件
  - 多城市: bj/sh
字段: 小区/区/面积/户型/朝向/楼层/建造年份/装修/总价/单价
"""
import re, time, random, sqlite3, json, sys
from datetime import datetime
from pathlib import Path
import requests

DB = "db/house.db"
UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 14_0 like Mac OS X) "
      "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/14.0 Mobile/15E148 Safari/604.1")
TODAY = datetime.now().strftime("%Y-%m-%d")
PROG = Path("data/raw/anjuke_progress.json")


def new_session():
    s = requests.Session()
    s.headers.update({"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9",
                      "Referer": "https://m.anjuke.com/"})
    return s


def get(s, url, delay=(4, 8)):
    time.sleep(random.uniform(*delay))
    for i in range(3):
        try:
            r = s.get(url, timeout=15)
            if r.status_code == 200 and "captcha" not in r.url and len(r.text) > 10000:
                return r.text
            if r.status_code == 302:
                print(f"    限流302, 休息120s")
                time.sleep(120)
        except Exception:
            pass
        time.sleep(10)
    return None


def parse_detail(html):
    d = {}
    def ext(pat):
        m = re.search(pat, html)
        return m.group(1).strip() if m else None
    d["community"] = ext(r'([一-龥A-Za-z0-9·\-()（）]{2,25}(?:小区|花园|苑|公寓|城|府|新村|大院|家园|别墅))')
    d["layout"] = ext(r'(\d室\d厅)')
    d["area"] = ext(r'(\d+\.?\d*)\s*㎡')
    d["total_price"] = ext(r'(\d+\.?\d*)\s*万')
    d["unit_price"] = ext(r'(\d+)\s*元/㎡?')
    d["orientation"] = ext(r'朝\s*([东南西北]{1,4})')
    d["build_year"] = ext(r'(\d{4})\s*年')
    d["renovation"] = ext(r'(精装|简装|毛坯|豪装)')
    return d


def load_prog():
    return json.loads(PROG.read_text()) if PROG.exists() else {}


def save_prog(p):
    PROG.parent.mkdir(parents=True, exist_ok=True)
    PROG.write_text(json.dumps(p))


def num(v):
    try: return float(v) if v else None
    except: return None


def crawl(city, max_pages=200, start_page=1):
    conn = sqlite3.connect(DB)
    conn.execute("""CREATE TABLE IF NOT EXISTS fact_anjuke_listing(
      deal_id TEXT PRIMARY KEY, city TEXT, community TEXT, district TEXT, bizcircle TEXT,
      total_price REAL, unit_price REAL, area REAL, layout TEXT, orientation TEXT,
      floor TEXT, build_year REAL, renovation TEXT, community_avg_price REAL,
      source TEXT, snapshot_date TEXT)""")
    prog = load_prog()
    key = f"{city}_page"
    pg = prog.get(key, start_page)
    s = new_session()
    n = 0
    while pg <= max_pages:
        url = f"https://m.anjuke.com/{city}/sale/p{pg}/" if pg > 1 else f"https://m.anjuke.com/{city}/sale/"
        html = get(s, url)
        if not html:
            print(f"  {city} p{pg} 失败(限流), 保存进度, 稍后继续")
            break
        ids = list(dict.fromkeys(re.findall(rf"/{city}/sale/(S\d+)/", html)))
        if not ids:
            print(f"  {city} p{pg} 无房源(可能限流), 停")
            break
        print(f"  {city} p{pg}: {len(ids)}房源")
        for lid in ids:
            dh = get(s, f"https://m.anjuke.com/{city}/sale/{lid}/", delay=(3, 6))
            if not dh: continue
            d = parse_detail(dh)
            if not d.get("community"): continue
            conn.execute("""INSERT OR REPLACE INTO fact_anjuke_listing
              (deal_id,city,community,total_price,unit_price,area,layout,orientation,
               build_year,renovation,source,snapshot_date)
              VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
              (lid,city,d.get("community"),num(d["total_price"]),num(d["unit_price"]),
               num(d["area"]),d.get("layout"),d.get("orientation"),num(d["build_year"]),
               d.get("renovation"),f"anjuke_{TODAY[:7]}",TODAY))
            n += 1
        conn.commit()
        prog[key] = pg + 1
        save_prog(prog)
        pg += 1
        if n % 50 == 0:
            time.sleep(random.uniform(30, 60))  # 长休息
    c = conn.execute("SELECT COUNT(*) FROM fact_anjuke_listing WHERE city=?",(city,)).fetchone()[0]
    print(f"  {city} 累计 {c} 条")
    conn.close()


if __name__ == "__main__":
    cities = sys.argv[1].split(",") if len(sys.argv) > 1 else ["bj", "sh"]
    maxp = int(sys.argv[2]) if len(sys.argv) > 2 else 200
    for c in cities:
        print(f"===== 爬 {c} =====")
        crawl(c, maxp)
