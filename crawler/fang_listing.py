#!/usr/bin/env python3
"""房天下上海挂牌采集 (Playwright, 无验证码).

关键发现:
  - sh.esf.fang.com/house/i3{page}/ 分页可访问 (i32=第2页, i3100=第100页)
  - 每页60条, 列表页直接含: 小区/户型/面积/楼层/朝向/总价/单价/地铁距离
  - 无需进详情页 -> 速度极快
  - 房天下是 vnvile Kaggle 数据的来源, 说明可持续爬

产出的字段比5i5j更全(含地铁距离)。

用法: python crawler/fang_listing.py sh 100
"""
import re, time, random, sqlite3, sys, json
from datetime import datetime
from pathlib import Path
from playwright.sync_api import sync_playwright

DB = "db/house.db"
TODAY = datetime.now().strftime("%Y-%m-%d")
PROG = Path("data/raw/fang_progress.json")


def parse_card(txt):
    """解析单个房源卡片文本."""
    d = {}
    lines = [l.strip() for l in txt.split("\n") if l.strip()]
    # 标题(第一行)
    d["title"] = lines[0] if lines else None
    # 户型/面积/楼层/朝向
    for l in lines:
        m = re.match(r"(\d室\d厅)\s*\|\s*([\d.]+)㎡\s*\|\s*([^|]+)\s*\|\s*([^|]+)", l)
        if m:
            d["layout"], d["area"], d["floor"], d["orientation"] = m.groups()
            break
    # 小区名: 户型行(含"|")的下一行
    ci = None
    for i, l in enumerate(lines):
        if "㎡" in l and "|" in l:
            ci = i; break
    if ci is not None and ci + 1 < len(lines):
        d["community"] = lines[ci + 1].strip()
        if ci + 2 < len(lines):
            d["location"] = lines[ci + 2].strip()
    # 总价/单价
    m = re.search(r"(\d+\.?\d*)万", txt)
    d["total_price"] = m.group(1) if m else None
    m = re.search(r"(\d+)元/㎡", txt)
    d["unit_price"] = m.group(1) if m else None
    # 地铁距离
    m = re.search(r"距(\d+号线)(\S+?)站约(\d+)米", txt)
    if m:
        d["metro_line"], d["metro_station"], d["metro_dist"] = m.group(1), m.group(2), m.group(3)
    return d


def crawl(city="sh", max_pages=100, start=1):
    conn = sqlite3.connect(DB, timeout=60)
    conn.execute("PRAGMA busy_timeout=60000")
    conn.execute("""CREATE TABLE IF NOT EXISTS fact_fang_listing(
      listing_id TEXT PRIMARY KEY, city TEXT, community TEXT, location TEXT,
      layout TEXT, area REAL, floor TEXT, orientation TEXT, total_price REAL,
      unit_price REAL, metro_line TEXT, metro_station TEXT, metro_dist INTEGER,
      title TEXT, snapshot_date TEXT)""")
    prog = json.loads(PROG.read_text()) if PROG.exists() else {}
    pg = prog.get(city, start)
    n = 0
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True, args=["--disable-blink-features=AutomationControlled", "--disable-web-security"])
        ctx = b.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36",
            locale="zh-CN", viewport={"width": 1920, "height": 1080})
        page = ctx.new_page()
        while pg <= max_pages:
            url = f"https://{city}.esf.fang.com/house/i3{pg}/"
            try:
                page.goto(url, timeout=30000)
                page.wait_for_timeout(random.randint(2000, 3500))
                t = page.inner_text("body")
                if "验证" in t[:300] or "滑动" in t[:300]:
                    print(f"  p{pg} 验证码, 停"); break
                cards = page.eval_on_selector_all(
                    ".shop_list dl",
                    "els=>els.map(e=>({txt:e.innerText, url:(e.querySelector('a[href*=chushou]')||{}).href}))")
                if not cards:
                    print(f"  p{pg} 无房源, 停"); break
                for c in cards:
                    d = parse_card(c["txt"])
                    lid = None
                    if c.get("url"):
                        m = re.search(r"(\d+_\d+)\.htm", c["url"])
                        lid = m.group(1) if m else c["url"]
                    if not lid or not d.get("community"):
                        continue
                    conn.execute("""INSERT OR REPLACE INTO fact_fang_listing
                      (listing_id,city,community,location,layout,area,floor,orientation,
                       total_price,unit_price,metro_line,metro_station,metro_dist,title,snapshot_date)
                      VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                      (lid, city, d.get("community"), d.get("location"), d.get("layout"),
                       float(d["area"]) if d.get("area") else None, d.get("floor"),
                       d.get("orientation"),
                       float(d["total_price"]) if d.get("total_price") else None,
                       float(d["unit_price"]) if d.get("unit_price") else None,
                       d.get("metro_line"), d.get("metro_station"),
                       int(d["metro_dist"]) if d.get("metro_dist") else None,
                       d.get("title"), TODAY))
                    n += 1
                conn.commit()
                prog[city] = pg + 1
                PROG.parent.mkdir(parents=True, exist_ok=True)
                PROG.write_text(json.dumps(prog))
                if pg % 10 == 0:
                    print(f"  p{pg}: 累计{n}条")
                pg += 1
                time.sleep(random.uniform(1.5, 3))
            except Exception as e:
                print(f"  p{pg} ERR {str(e)[:50]}")
                break
        b.close()
    c = conn.execute("SELECT COUNT(*) FROM fact_fang_listing WHERE city=?", (city,)).fetchone()[0]
    print(f"  {city} 房天下累计: {c}")
    conn.close()


if __name__ == "__main__":
    city = sys.argv[1] if len(sys.argv) > 1 else "sh"
    maxp = int(sys.argv[2]) if len(sys.argv) > 2 else 100
    crawl(city, maxp)
