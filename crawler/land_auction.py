#!/usr/bin/env python3
"""京沪土地招拍挂成交爬虫 —— 土地溢价率供给预期因子数据源。

数据源（2026-10-10 实测）：
- 北京：规自委"土地成交一览表" JSON 接口（无反爬，requests 直连）
    列表: GET https://yewu.ghzrzyw.beijing.gov.cn/zkdncms/tdgltdsc/tdcjylb/esSearchList
          ?page=N&limit=M[&year=YYYY]      —— 列表自带起始价/成交价/竞得人/成交时间
    页面: https://yewu.ghzrzyw.beijing.gov.cn/gwxxfb/tdsc/tdcjylb.html
- 上海：土地市场"交易结果"（瑞数动态反爬，需 Playwright 页面上下文 fetch 携带动态 cookie）
    列表: POST /shtdsc/jy/api/result/list   page,limit,busType=出让地块
          —— 只有 地块名称/公告号/竞得人/成交价/竞得日期 + resultId
    详情: GET  /shtdsc/jy/api/result/info/{resultId}  —— 区域/用途/出让面积/容积率（已成交地块无起始价）
    起始价: 需按公告号走 POST /shtdsc/jy/api/wz/blockInfo/list 反查 appId，
            再 GET /shtdsc/jy/api/wz/blockInfo/info/{appId}
            （须带 X-Requested-With: XMLHttpRequest，否则瑞数降级返回空壳）

输出: data/raw/{city}/land_{YYYY-MM-DD}.csv
字段: land_id, city, district, location, deal_date, start_price, deal_price,
      premium_rate, buyer, usage, building_area, floor_price, source_url, crawl_ts
      premium_rate = (deal_price - start_price)/start_price*100  （两侧价格齐备时自动计算）
      floor_price  = deal_price*1e4/building_area                 （未直接给出时计算）

用法：
    # 北京（requests，无需浏览器）
    python crawler/land_auction.py --city bj --max-pages 999
    # 上海（playwright）
    uv run --with playwright python crawler/land_auction.py --city sh --max-pages 4
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import json
import os
import random
import re
import sys
import time
from typing import Any, Optional

import requests

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------

BJ_LIST_API = "https://yewu.ghzrzyw.beijing.gov.cn/zkdncms/tdgltdsc/tdcjylb/esSearchList"
BJ_PAGE_URL = "https://yewu.ghzrzyw.beijing.gov.cn/gwxxfb/tdsc/tdcjylb.html"
BJ_DETAIL_API = "https://yewu.ghzrzyw.beijing.gov.cn/zkdncms/tdgltdsc/esSearchDetail/{id}"

SH_BASE = "https://biz.ghzyj.sh.gov.cn"
SH_INDEX = SH_BASE + "/shtdsc/jy/view/web/transaction/index.html"
SH_RESULT_LIST = "/shtdsc/jy/api/result/list"
SH_RESULT_INFO = "/shtdsc/jy/api/result/info/"
SH_BLOCK_LIST = "/shtdsc/jy/api/wz/blockInfo/list"
SH_BLOCK_INFO = "/shtdsc/jy/api/wz/blockInfo/info/"

# 北京市行政区区划代码（county 字段）
BJ_DISTRICTS = {
    "110101": "东城区", "110102": "西城区", "110105": "朝阳区", "110106": "丰台区",
    "110107": "石景山区", "110108": "海淀区", "110109": "门头沟区", "110111": "房山区",
    "110112": "通州区", "110113": "顺义区", "110114": "昌平区", "110115": "大兴区",
    "110116": "怀柔区", "110117": "平谷区", "110118": "密云区", "110119": "延庆区",
    "110120": "北京经济技术开发区",  # 经开区（亦庄，非法定区划但规自委单列）
}

SH_DISTRICTS = [
    "黄浦", "徐汇", "长宁", "静安", "普陀", "虹口", "杨浦", "闵行", "宝山",
    "嘉定", "浦东", "金山", "松江", "青浦", "奉贤", "崇明",
]

FIELDS = [
    "land_id", "city", "district", "location", "deal_date",
    "start_price", "deal_price", "premium_rate", "buyer", "usage",
    "building_area", "floor_price", "source_url", "crawl_ts",
]

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "zh-CN,zh;q=0.9",
}

# ---------------------------------------------------------------------------
# 通用工具
# ---------------------------------------------------------------------------


def polite_sleep(lo: float = 2.0, hi: float = 3.0) -> None:
    time.sleep(random.uniform(lo, hi))


def to_float(v: Any) -> Optional[float]:
    if v is None:
        return None
    s = str(v).strip().replace(",", "")
    if s in ("", "-", "—", "无"):
        return None
    try:
        return float(s)
    except ValueError:
        m = re.search(r"-?\d+(?:\.\d+)?", s)
        return float(m.group(0)) if m else None


def calc_premium(start: Optional[float], deal: Optional[float]) -> Optional[float]:
    if start and deal is not None and start > 0:
        return round((deal - start) / start * 100, 4)
    return None


def calc_floor_price(deal_wan: Optional[float], area_sqm: Optional[float]) -> Optional[float]:
    """楼面价(元/㎡) = 成交价(万元)*1e4 / 规划建筑面积(㎡)"""
    if deal_wan and area_sqm and area_sqm > 0:
        return round(deal_wan * 1e4 / area_sqm, 2)
    return None


def make_land_id(city: str, deal_date: str, location: str) -> str:
    raw = f"{city}|{deal_date}|{location}"
    return city.upper() + "-" + hashlib.md5(raw.encode("utf-8")).hexdigest()[:12]


def crawl_ts() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


def out_path(city: str) -> str:
    today = dt.date.today().isoformat()
    d = os.path.join("data", "raw", city)
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, f"land_{today}.csv")


def write_csv(city: str, rows: list[dict]) -> str:
    path = out_path(city)
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        for r in rows:
            w.writerow({k: ("" if r.get(k) is None else r.get(k)) for k in FIELDS})
    return path


# ---------------------------------------------------------------------------
# 北京：规自委土地成交一览表（纯 JSON，requests 直连）
# ---------------------------------------------------------------------------


def bj_row(rec: dict[str, Any]) -> Optional[dict]:
    land_id = (rec.get("landid") or "").strip()
    location = (rec.get("title") or rec.get("landlocation") or "").strip()
    deal_dt = (rec.get("chegnJiaoShiJian") or "").strip()
    deal_date = deal_dt[:10] if deal_dt else ""
    if not (land_id or (location and deal_date)):
        return None
    if not land_id:
        land_id = make_land_id("bj", deal_date, location)

    start = to_float(rec.get("startprice"))
    deal = to_float(rec.get("chengJiaoJinE"))
    # 规划建筑面积：maxarea 为建筑控制规模上限；minarea>0 时为下限区间，取上限
    area = to_float(rec.get("maxarea")) or to_float(rec.get("buildingarea")) or None
    county = str(rec.get("county") or "").strip()
    usage = (rec.get("landusetype2") or rec.get("landusetype1DictText") or "").strip()

    return {
        "land_id": land_id,
        "city": "bj",
        "district": BJ_DISTRICTS.get(county, county or None),
        "location": location or (rec.get("landlocation") or "").strip(),
        "deal_date": deal_date,
        "start_price": start,
        "deal_price": deal,
        "premium_rate": calc_premium(start, deal),
        "buyer": (rec.get("jingDeRen") or "").strip() or None,
        "usage": usage or None,
        "building_area": area,
        "floor_price": calc_floor_price(deal, area),
        "source_url": BJ_PAGE_URL + f" (api: esSearchList, id={rec.get('id','')})",
        "crawl_ts": crawl_ts(),
    }


def crawl_bj(max_pages: int = 999, limit: int = 50,
             start_year: Optional[int] = None) -> list[dict]:
    """拉取北京土地成交一览。政府接口 count 返回总量，翻页到无数据为止。"""
    sess = requests.Session()
    sess.headers.update(HEADERS)
    rows: list[dict] = []
    seen: set[str] = set()

    params: dict[str, Any] = {"page": 1, "limit": limit}
    if start_year:
        params["year"] = start_year

    r = sess.get(BJ_LIST_API, params=params, timeout=30)
    r.raise_for_status()
    payload = r.json()
    if str(payload.get("code")) != "0":
        raise RuntimeError(f"北京接口返回异常: {payload.get('msg')}")
    total = int(payload.get("count") or 0)
    print(f"[bj] 接口总量 count={total}（year={start_year or '全部'}）", flush=True)

    for rec in payload.get("data", []):
        row = bj_row(rec)
        if row and row["land_id"] not in seen:
            seen.add(row["land_id"])
            rows.append(row)

    pages = min(max_pages, (total + limit - 1) // limit)
    for page in range(2, pages + 1):
        polite_sleep(2.0, 3.0)
        params["page"] = page
        try:
            r = sess.get(BJ_LIST_API, params=params, timeout=30)
            r.raise_for_status()
            payload = r.json()
        except Exception as e:  # noqa: BLE001
            print(f"[bj] page {page} 抓取失败: {e}", flush=True)
            continue
        data = payload.get("data") or []
        if not data:
            break
        for rec in data:
            row = bj_row(rec)
            if row and row["land_id"] not in seen:
                seen.add(row["land_id"])
                rows.append(row)
        if page % 10 == 0 or page == pages:
            print(f"[bj] page {page}/{pages} 累计 {len(rows)} 条", flush=True)

    print(f"[bj] 完成：{len(rows)} 条", flush=True)
    return rows


# ---------------------------------------------------------------------------
# 上海：土地市场交易结果（瑞数反爬 -> Playwright 页面上下文 fetch）
# ---------------------------------------------------------------------------

SH_UA = HEADERS["User-Agent"]


def _sh_fetch(pg, url: str, body: Optional[str] = None,
              headers: Optional[dict] = None) -> str:
    """在已加载上海土地市场页面的上下文中发 fetch（携带瑞数动态 cookie）。
    浏览器侧 30s 超时 + playwright 侧 60s 超时，防止个别请求挂死整个任务。"""
    js = """async ([url, body, headers]) => {
        const h = {'Content-Type': 'application/x-www-form-urlencoded'};
        if (headers) Object.assign(h, headers);
        const opt = {headers: h, signal: AbortSignal.timeout(30000)};
        if (body !== null) { opt.method = 'POST'; opt.body = body; }
        const resp = await fetch(url, opt);
        return await resp.text();
    }"""
    try:
        pg.set_default_timeout(60000)  # evaluate 无独立 timeout 参数，用上下文默认超时
        return pg.evaluate(js, [url, body, headers])
    finally:
        pg.set_default_timeout(30000)


def _sh_parse_list(html: str) -> list[dict]:
    """解析交易结果列表页：<tr><td><a onclick="jumpR("id")">名称</a></td>
    <td>公告号</td><td>竞得人</td><td>成交价</td><td>竞得日期</td></tr>"""
    out = []
    tbody = re.search(r"<tbody[^>]*>(.*?)</tbody>", html, re.S)
    if not tbody:
        return out
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", tbody.group(1), re.S):
        tds = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)
        if len(tds) < 5:
            continue
        m = re.search(r'jumpR\(&quot;([^&]+)&quot;\)"?>(.*?)</a>', tds[0], re.S)
        if not m:
            continue
        rid = m.group(1).strip()
        name = re.sub(r"<[^>]+>", "", m.group(2)).strip()
        buyer = re.sub(r"<[^>]+>", "", tds[2]).strip()
        price = to_float(re.sub(r"<[^>]+>", "", tds[3]))
        date = re.sub(r"<[^>]+>", "", tds[4]).strip()
        out.append({
            "result_id": rid, "name": name,
            "notice_no": re.sub(r"<[^>]+>", "", tds[1]).strip(),
            "buyer": buyer, "deal_price": price, "deal_date": date,
        })
    return out


def _sh_kv(html: str) -> dict[str, str]:
    """从详情页抽取 <th>key</th><td>value</td> 对。"""
    txt = re.sub(r"<script.*?</script>", "", html, flags=re.S)
    kv: dict[str, str] = {}
    # th 与 td 之间可能有 </tr><tr> 等标签间隔，用非贪婪跨标签匹配
    for k, v in re.findall(r"<th[^>]*>([^<]+)</th>(?:(?!</?t[dh][^>]*>).)*?<td[^>]*>(.*?)</td>",
                           txt, re.S):
        key = k.strip().rstrip("：:")
        val = re.sub(r"<[^>]+>", "", v).strip()
        if key and key not in kv:
            kv[key] = val
    return kv


def _sh_district(name: str, kv: dict[str, str]) -> Optional[str]:
    region = kv.get("所属区域") or kv.get("所属区县") or ""
    if region:
        return region.strip()
    for d in SH_DISTRICTS:
        if d in name:
            return d + "区"
    return None


def _sh_building_area(kv: dict[str, str]) -> tuple[Optional[float], bool]:
    """返回 (规划建筑面积㎡, 是否估算)。
    上海详情无直接规划建面：优先显式字段，缺失时用 Σ出让面积×容积率 估算。
    注意：出让面积/容积率字段常为 "地块A:2.2;地块B:1.8" 多段格式。"""
    for k in ("规划建筑面积", "建筑面积", "地上建筑面积"):
        if kv.get(k):
            v = to_float(kv[k])
            if v:
                return v, False
    land = to_float(kv.get("出让面积(㎡)") or kv.get("出让面积"))
    far_txt = kv.get("容积率") or ""
    if land:
        fars = [float(x) for x in re.findall(r"(\d+(?:\.\d+)?)", far_txt)]
        fars = [x for x in fars if 0 < x < 20]
        if fars:
            # 多子地块时面积未分劈，用平均容积率估算整体建面
            return round(land * (sum(fars) / len(fars)), 2), True
        return None, False
    return None, False


def _sh_usage(kv: dict[str, str]) -> Optional[str]:
    u = kv.get("土地用途") or ""
    if not u:
        return None
    # "113-07地块:普通商品房;113-08地块:文体用地" -> 去地块前缀，用途去重
    parts = re.split(r"[;；]", u)
    uses = []
    for p in parts:
        p = p.split(":")[-1].split("：")[-1].strip()
        if p and p not in uses:
            uses.append(p)
    return "、".join(uses) if uses else u


def crawl_sh(max_pages: int = 4, limit: int = 500, headless: bool = True,
             with_detail: bool = True,
             resume: Optional[str] = None) -> list[dict]:
    """
    resume: 指向已存在的 CSV（上次中断的产物），加载其中的 land_id/start_price
            跳过已有起始价的记录，实现断点续传。
    """
    from playwright.sync_api import sync_playwright

    rows: list[dict] = []
    seen: set[str] = set()
    resumed: dict[str, dict] = {}
    if resume and os.path.exists(resume):
        with open(resume, encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                if r.get("land_id") and r.get("start_price"):
                    resumed[r["land_id"]] = r
        print(f"[sh] resume: 复用 {len(resumed)} 条已有起始价记录", flush=True)

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=headless,
            args=["--disable-blink-features=AutomationControlled"],
        )
        ctx = browser.new_context(
            user_agent=SH_UA,
            viewport={"width": 1440, "height": 900},
            locale="zh-CN",
        )
        pg = ctx.new_page()
        pg.goto(SH_INDEX, wait_until="domcontentloaded", timeout=60000)
        pg.wait_for_timeout(6000)  # 等瑞数动态 cookie 就绪
        print("[sh] 首页加载完成，开始拉取交易结果列表", flush=True)

        items: list[dict] = []
        for page in range(1, max_pages + 1):
            body = f"page={page}&limit={limit}&busType=" + requests.utils.quote("出让地块")
            html = _sh_fetch(pg, SH_RESULT_LIST, body)
            batch = _sh_parse_list(html)
            if not batch:
                print(f"[sh] page {page} 无数据，停止翻页", flush=True)
                break
            items.extend(batch)
            dates = sorted(b["deal_date"] for b in batch if b["deal_date"])
            print(f"[sh] 列表 page {page}: {len(batch)} 条 "
                  f"({dates[0] if dates else '?'} ~ {dates[-1] if dates else '?'})", flush=True)
            if len(batch) < limit:
                break
            polite_sleep(2.0, 3.0)

        print(f"[sh] 列表合计 {len(items)} 条，开始逐条抓详情（起始价/用途/面积）", flush=True)

        for i, it in enumerate(items, 1):
            notice_no = it["notice_no"] or make_land_id("sh", it["deal_date"], it["name"])
            row = {
                "land_id": f"SH-{notice_no}" if it["notice_no"] else notice_no,
                "city": "sh",
                "district": None,
                "location": it["name"],
                "deal_date": it["deal_date"],
                "start_price": None,
                "deal_price": it["deal_price"],
                "premium_rate": None,
                "buyer": it["buyer"] or None,
                "usage": None,
                "building_area": None,
                "floor_price": None,
                "source_url": SH_BASE + SH_RESULT_INFO + it["result_id"],
                "crawl_ts": crawl_ts(),
            }
            if row["land_id"] in seen:
                continue
            seen.add(row["land_id"])

            # 断点复用：已有完整记录直接采用，跳过详情请求
            if row["land_id"] in resumed:
                rows.append(resumed[row["land_id"]])
                continue

            if with_detail:
                try:
                    # 步骤1: result/info 详情（竞得价/竞得人/竞得日期复核 + 区域/用途/面积）
                    detail = _sh_fetch(pg, SH_RESULT_INFO + it["result_id"])
                    kv = _sh_kv(detail)
                    row["district"] = _sh_district(it["name"], kv)
                    row["usage"] = _sh_usage(kv)
                    start = to_float(kv.get("起始价（万元）") or kv.get("起始价(万元)")
                                     or kv.get("起始价"))
                    # 步骤2: 已成交地块的 result/info 通常无起始价，
                    #         需按公告号查 wz/blockInfo（同一 result_id 直连被瑞数降级）。
                    #         该页含"起始价（万元）"——注意有"竞买申请人数"行干扰，
                    #         to_float 从 "起始价（万元）" 的 td 取值不会串行。
                    if start is None and it["notice_no"]:
                        blk_html = _sh_fetch(
                            pg, SH_BLOCK_LIST,
                            "busType=" + requests.utils.quote("出让地块")
                            + "&blockNoticeNo=" + requests.utils.quote(it["notice_no"]))
                        m = re.search(r'jumpB\(&quot;([^&]+)&quot;\)', blk_html)
                        if m:
                            polite_sleep(1.0, 1.8)
                            binfo = _sh_fetch(pg, SH_BLOCK_INFO + m.group(1),
                                              headers={"X-Requested-With": "XMLHttpRequest"})
                            bkv = _sh_kv(binfo)
                            start = to_float(bkv.get("起始价（万元）") or bkv.get("起始价(万元)")
                                             or bkv.get("起始价"))
                            if start is not None:
                                row["source_url"] += " | " + SH_BASE + SH_BLOCK_INFO + m.group(1)
                    row["start_price"] = start
                    if os.environ.get("LAND_DEBUG"):
                        with open(f"/tmp/sh_detail_{it['result_id']}.html", "w", encoding="utf-8") as fh:
                            fh.write(detail)
                        print(f"    [debug] kv keys: {list(kv.keys())}", flush=True)
                    area, estimated = _sh_building_area(kv)
                    row["building_area"] = area
                    if estimated and area:
                        row["usage"] = (row["usage"] or "") + "[建面按出让面积×容积率估算]"
                    row["premium_rate"] = calc_premium(start, row["deal_price"])
                    row["floor_price"] = calc_floor_price(row["deal_price"], area)
                except Exception as e:  # noqa: BLE001
                    print(f"[sh] 详情失败 {it['result_id']}: {e}", flush=True)

            rows.append(row)
            if i % 25 == 0 or i == len(items):
                print(f"[sh] 详情 {i}/{len(items)}", flush=True)
            if i % 100 == 0:  # 周期性落盘，中断后可用 --resume 续传
                partial = write_csv("sh", rows)
                print(f"[sh] 进度已保存 {partial} ({len(rows)} 条)", flush=True)
            if with_detail:
                polite_sleep(2.0, 3.0)

        browser.close()

    print(f"[sh] 完成：{len(rows)} 条", flush=True)
    return rows


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------


def main() -> None:
    ap = argparse.ArgumentParser(description="京沪土地招拍挂成交爬虫")
    ap.add_argument("--city", required=True, choices=["bj", "sh"])
    ap.add_argument("--max-pages", type=int, default=999,
                    help="列表最大翻页数（北京每页50条；上海每页 limit 条）")
    ap.add_argument("--limit", type=int, default=None,
                    help="每页条数（默认 北京50 / 上海500）")
    ap.add_argument("--start-year", type=int, default=None,
                    help="北京可选：只抓某一年（接口 year 参数）")
    ap.add_argument("--no-detail", action="store_true",
                    help="上海：只抓列表（快，但缺起始价/溢价率/用途/建面）")
    ap.add_argument("--resume", default=None, metavar="CSV",
                    help="上海：断点续传，传入上次（中断的）输出 CSV 路径")
    ap.add_argument("--headed", action="store_true", help="上海：有头模式调试")
    args = ap.parse_args()

    if args.city == "bj":
        rows = crawl_bj(max_pages=args.max_pages, limit=args.limit or 50,
                        start_year=args.start_year)
    else:
        rows = crawl_sh(max_pages=args.max_pages, limit=args.limit or 500,
                        headless=not args.headed, with_detail=not args.no_detail,
                        resume=args.resume)

    if not rows:
        print("未抓到任何数据", file=sys.stderr)
        sys.exit(1)

    path = write_csv(args.city, rows)
    n_premium = sum(1 for r in rows if r.get("premium_rate") is not None)
    print(f"输出 {path}  共 {len(rows)} 条，其中可算溢价率 {n_premium} 条", flush=True)


if __name__ == "__main__":
    main()
