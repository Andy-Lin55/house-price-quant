#!/usr/bin/env python3
"""北京安居客单套房挂牌采集(补当前时点).

安居客只提供当前挂牌, 故采集的是"采集时点"的快照(2026-10).
字段: 小区/区/街道/面积/朝向/楼层/建造年份/装修/总价/单价/户型
通道: m.anjuke.com/bj/sale/ 列表 + 详情页(200可爬)
"""
import re, time, random, sqlite3, json
from datetime import datetime
from pathlib import Path
import requests

DB = "db/house.db"
UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 14_0 like Mac OS X) "
      "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/14.0 Mobile/15E148 Safari/604.1")
S = requests.Session(); S.headers.update({"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9"})
TODAY = datetime.now().strftime("%Y-%m-%d")


def get(url, delay=(1.5, 2.5)):
    time.sleep(random.uniform(*delay))
    for i in range(3):
        try:
            r = S.get(url, timeout=12)
            if r.status_code == 200 and "captcha" not in r.url and "antibot" not in r.text[:500]:
                return r.text
        except Exception:
            pass
        time.sleep(3)
    return None


def parse_listing(html):
    """详情页解析."""
    d = {}
    def ext(pat):
        m = re.search(pat, html)
        return m.group(1).strip() if m else None
    d["community"] = ext(r'([一-龥A-Za-z0-9·\-()（）]{2,25}(?:小区|花园|苑|公寓|城|府|新村|大院|家园|别墅|里|湾|园|广场|公馆|国际))')
    d["layout"] = ext(r'(\d室\d厅)')
    d["area"] = ext(r'(\d+\.?\d*)\s*㎡')
    d["total_price"] = ext(r'(\d+\.?\d*)\s*万')
    d["unit_price"] = ext(r'(\d+)\s*元/㎡')
    # 朝向/楼层/装修 在详情标签里
    d["orientation"] = ext(r'朝\s*([东南西北]{1,3})')
    d["build_year"] = ext(r'(\d{4})\s*年')
    d["renovation"] = ext(r'(精装|简装|毛坯|豪装)')
    return d


def main(max_pages=5):
    conn = sqlite3.connect(DB)
    conn.execute("""CREATE TABLE IF NOT EXISTS fact_anjuke_listing(
      deal_id TEXT PRIMARY KEY, city TEXT, community TEXT, district TEXT, bizcircle TEXT,
      total_price REAL, unit_price REAL, area REAL, layout TEXT, orientation TEXT,
      floor TEXT, build_year REAL, renovation TEXT, community_avg_price REAL,
      source TEXT, snapshot_date TEXT)""")
    n = 0
    for pg in range(1, max_pages + 1):
        url = f"https://m.anjuke.com/bj/sale/p{pg}/" if pg > 1 else "https://m.anjuke.com/bj/sale/"
        html = get(url)
        if not html:
            print(f"  p{pg} 失败/阻断"); break
        ids = list(dict.fromkeys(re.findall(r"/bj/sale/(S\d+)/", html)))
        print(f"  p{pg}: {len(ids)} 房源")
        for lid in ids:
            dh = get(f"https://m.anjuke.com/bj/sale/{lid}/")
            if not dh: continue
            d = parse_listing(dh)
            if not d.get("community"): continue
            def num(v):
                try: return float(v) if v else None
                except: return None
            conn.execute("""INSERT OR REPLACE INTO fact_anjuke_listing
              (deal_id,city,community,district,bizcircle,total_price,unit_price,area,
               layout,orientation,floor,build_year,renovation,source,snapshot_date)
              VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
              (lid,"bj",d.get("community"),None,None,num(d.get("total_price")),
               num(d.get("unit_price")),num(d.get("area")),d.get("layout"),
               d.get("orientation"),None,num(d.get("build_year")),d.get("renovation"),
               "anjuke_"+TODAY[:7],TODAY))
            n += 1
        conn.commit()
    c = conn.execute("SELECT COUNT(*) FROM fact_anjuke_listing WHERE city='bj'").fetchone()[0]
    print(f"北京安居客入库: {c} 条")
    conn.close()


if __name__ == "__main__":
    main()
