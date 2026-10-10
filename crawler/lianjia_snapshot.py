#!/usr/bin/env python3
"""链家二手房挂牌快照爬虫（核心模块）。

支持北京/上海列表页分页抓取，解析全部挂牌字段 + followInfo（关注数 + 上架时间）。
上架时间文本（如 "1个月以前发布" / "25天以前发布"）会转换为 days_on_market 整数。

用法:
    python crawler/lianjia_snapshot.py --city bj --max-pages 2
    python crawler/lianjia_snapshot.py --city sh --max-pages 1 --out-dir data/raw

输出:
    data/raw/{city}/{YYYY-MM-DD}.csv  （原始快照 CSV）
"""

from __future__ import annotations

import argparse
import csv
import logging
import random
import re
import sys
import time
from dataclasses import dataclass, field, asdict
from datetime import date, datetime
from html import unescape
from pathlib import Path
from typing import Optional

import urllib.request
import urllib.error

# ---------------------------------------------------------------------------
# 异常
# ---------------------------------------------------------------------------


class CaptchaBlockedError(RuntimeError):
    """链家风控：请求被重定向到验证码页（hip.lianjia.com/captcha）。

    实测（2026-10-10）：裸 HTTP 直连 pg1 可用，但 pg2+ 一律 302 到 captcha，
    与 UA/Cookie/Header 无关。遇到此异常应立即停止翻页（重试无意义），
    已抓取的部分页照常落盘。
    """


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """拦截 301/302/303/307 以便识别 captcha 重定向。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D102
        if "captcha" in newurl or "hip.lianjia.com" in newurl:
            raise CaptchaBlockedError(f"redirected to captcha: {newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------

CITY_HOSTS: dict[str, str] = {
    "bj": "https://bj.lianjia.com/ershoufang/",
    "sh": "https://sh.lianjia.com/ershoufang/",
}

USER_AGENTS: list[str] = [
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36 Edg/122.0.0.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 Safari/605.1.15",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
]

RETRY_TIMES = 3
RETRY_BACKOFF_SEC = 5.0

# 板块 → 行政区映射（用于补全 district，列表页不直接给出区名）
# 覆盖北京/上海常见板块；未命中时 district 留空，后续可用小区详情页补齐。
BIZCIRCLE_TO_DISTRICT: dict[str, dict[str, str]] = {
    "bj": {
        "双榆树": "海淀", "中关村": "海淀", "五道口": "海淀", "知春路": "海淀",
        "万柳": "海淀", "世纪城": "海淀", "上地": "海淀", "西二旗": "海淀",
        "清河": "海淀", "牡丹园": "海淀", "魏公村": "海淀", "紫竹桥": "海淀",
        "望京": "朝阳", "百子湾": "朝阳", "双井": "朝阳", "国贸": "朝阳",
        "朝青": "朝阳", "常营": "朝阳", "亚运村": "朝阳", "奥林匹克公园": "朝阳",
        "酒仙桥": "朝阳", "将台": "朝阳", "三元桥": "朝阳", "太阳宫": "朝阳",
        "芍药居": "朝阳", "十里堡": "朝阳", "垡头": "朝阳", "劲松": "朝阳",
        "潘家园": "朝阳", "华威桥": "朝阳", "团结湖": "朝阳", "三里屯": "朝阳",
        "工体": "朝阳", "呼家楼": "朝阳", "红庙": "朝阳", "定福庄": "朝阳",
        "管庄": "朝阳", "东坝": "朝阳", "望京新城": "朝阳",
        "金融街": "西城", "德胜门": "西城", "月坛": "西城", "西单": "西城",
        "西直门": "西城", "阜成门": "西城", "广安门外": "西城", "马连道": "西城",
        "长椿街": "西城", "陶然亭": "西城", "白纸坊": "西城", "牛街": "西城",
        "宣武门": "西城", "和平里": "东城", "安定门": "东城", "东直门": "东城",
        "东四": "东城", "灯市口": "东城", "建国门": "东城", "崇文门": "东城",
        "广渠门": "东城", "永定门": "东城", "方庄": "丰台", "角门": "丰台",
        "大红门": "丰台", "马家堡": "丰台", "草桥": "丰台", "玉泉营": "丰台",
        "丽泽": "丰台", "丰台科技园": "丰台", "总部基地": "丰台", "卢沟桥": "丰台",
        "青塔": "丰台", "岳各庄": "丰台", "菜户营": "丰台", "六里桥": "丰台",
        "石景山": "石景山", "鲁谷": "石景山", "八角": "石景山", "杨庄": "石景山",
        "苹果园": "石景山", "古城": "石景山", "模式口": "石景山",
        "回龙观": "昌平", "天通苑": "昌平", "霍营": "昌平", "立水桥": "昌平",
        "北七家": "昌平", "沙河": "昌平", "昌平县城": "昌平", "南邵": "昌平",
        "亦庄": "大兴", "旧宫": "大兴", "西红门": "大兴", "黄村": "大兴",
        "天宫院": "大兴", "枣园": "大兴", "高米店": "大兴", "瀛海": "大兴",
        "通州": "通州", "梨园": "通州", "九棵树": "通州", "北苑": "通州",
        "果园": "通州", "临河里": "通州", "武夷花园": "通州", "潞城": "通州",
        "马驹桥": "通州", "顺义": "顺义", "后沙峪": "顺义", "天竺": "顺义",
        "马坡": "顺义", "中央别墅区": "顺义",
        "房山": "房山", "长阳": "房山", "良乡": "房山", "窦店": "房山",
        "门头沟": "门头沟", "大兴": "大兴", "昌平": "昌平",
        "怀柔": "怀柔", "密云": "密云", "平谷": "平谷", "延庆": "延庆",
        "乔庄": "通州", "玉桥": "通州", "永顺": "通州", "宋庄": "通州",
        "亦庄开发区": "大兴", "庞各庄": "大兴", "榆垡": "大兴", "采育": "大兴",
        "石园": "顺义", "胜利": "顺义", "双丰": "顺义", "空港": "顺义",
        "南口": "昌平", "小汤山": "昌平", "阳坊": "昌平", "十三陵": "昌平",
        "燕园": "海淀", "香山": "海淀", "四季青": "海淀", "西北旺": "海淀",
        "温泉": "海淀", "苏家坨": "海淀", "甘家口": "海淀",
        "永定路": "海淀", "万寿路": "海淀", "羊坊店": "海淀", "田村": "海淀",
        "广安门内": "西城", "天桥": "西城", "椿树": "西城", "大栅栏": "西城",
        "右安门": "西城", "西长安街": "西城",
        "前门": "东城", "天坛": "东城", "龙潭湖": "东城", "体育馆路": "东城",
        "朝阳门": "东城", "北京站": "东城", "王府井": "东城", "景山": "东城",
        "六里屯": "朝阳", "麦子店": "朝阳", "燕莎": "朝阳", "丽都": "朝阳",
        "大山子": "朝阳", "来广营": "朝阳", "孙河": "朝阳", "崔各庄": "朝阳",
        "金盏": "朝阳", "豆各庄": "朝阳", "王四营": "朝阳", "十八里店": "朝阳",
        "南磨房": "朝阳", "高碑店": "朝阳", "三间房": "朝阳", "双桥": "朝阳",
        "大望路": "朝阳", "四惠": "朝阳", "慈云寺": "朝阳", "八里庄": "朝阳",
        "岳各庄": "丰台", "北大地": "丰台", "科技园区": "丰台", "看丹桥": "丰台",
        "花乡": "丰台", "新发地": "丰台", "南苑": "丰台", "和义": "丰台",
        "云岗": "丰台", "长辛店": "丰台", "王佐": "丰台", "宛平": "丰台",
        "永乐店": "通州", "张家湾": "通州", "西集": "通州", "漷县": "通州",
        "于家务": "通州", "台湖": "通州", "次渠": "通州",
    },
    "sh": {
        "陆家嘴": "浦东", "张江": "浦东", "金桥": "浦东", "外高桥": "浦东",
        "三林": "浦东", "北蔡": "浦东", "花木": "浦东", "塘桥": "浦东",
        "洋泾": "浦东", "潍坊": "浦东", "源深": "浦东", "周浦": "浦东",
        "康桥": "浦东", "川沙": "浦东", "唐镇": "浦东", "合庆": "浦东",
        "惠南": "浦东", "临港新城": "浦东", "书院": "浦东", "航头": "浦东",
        "人民广场": "黄浦", "外滩": "黄浦", "南京东路": "黄浦", "豫园": "黄浦",
        "老西门": "黄浦", "新天地": "黄浦", "淮海中路": "黄浦", "打浦桥": "黄浦",
        "徐家汇": "徐汇", "漕河泾": "徐汇", "田林": "徐汇", "龙华": "徐汇",
        "长桥": "徐汇", "华泾": "徐汇", "衡山路": "徐汇", "建国西路": "徐汇",
        "中山公园": "长宁", "虹桥": "长宁", "古北": "长宁", "天山": "长宁",
        "北新泾": "长宁", "仙霞": "长宁", "新华路": "长宁", "江苏路": "长宁",
        "静安寺": "静安", "南京西路": "静安", "曹家渡": "静安", "大宁": "静安",
        "彭浦": "静安", "闸北公园": "静安", "不夜城": "静安", "西藏北路": "静安",
        "五角场": "杨浦", "鞍山": "杨浦", "控江路": "杨浦", "黄兴公园": "杨浦",
        "新江湾城": "杨浦", "中原": "杨浦", "东外滩": "杨浦",
        "虹口足球场": "虹口", "四川北路": "虹口", "凉城": "虹口", "曲阳": "虹口",
        "北外滩": "虹口", "临平路": "虹口", "江湾镇": "虹口",
        "普陀": "普陀", "长寿路": "普陀", "曹杨": "普陀", "长风": "普陀",
        "真如": "普陀", "万里": "普陀", "桃浦": "普陀", "长征": "普陀",
        "莘庄": "闵行", "七宝": "闵行", "古美": "闵行", "龙柏": "闵行",
        "金虹桥": "闵行", "春申": "闵行", "颛桥": "闵行", "吴泾": "闵行",
        "浦江镇": "闵行", "马桥": "闵行", "江川路": "闵行",
        "宝山": "宝山", "共康": "宝山", "大华": "宝山", "顾村": "宝山",
        "杨行": "宝山", "月浦": "宝山", "罗店": "宝山", "淞南": "宝山",
        "嘉定": "嘉定", "安亭": "嘉定", "江桥": "嘉定", "南翔": "嘉定",
        "菊园新区": "嘉定", "嘉定新城": "嘉定",
        "松江": "松江", "九亭": "松江", "泗泾": "松江", "佘山": "松江",
        "松江大学城": "松江", "新桥": "松江",
        "青浦": "青浦", "徐泾": "青浦", "赵巷": "青浦", "朱家角": "青浦",
        "奉贤": "奉贤", "南桥": "奉贤", "金山": "金山", "崇明": "崇明",
    },
}

# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------


@dataclass
class ListingRecord:
    """一条挂牌快照的原始记录（CSV 落盘前）。"""

    hhid: str
    city: str
    title: str
    link: str
    community: str = ""
    bizcircle: str = ""
    district: str = ""
    total_price: Optional[float] = None      # 万
    unit_price: Optional[float] = None       # 元/平
    layout: str = ""
    area: Optional[float] = None             # 平
    orientation: str = ""
    fitment: str = ""
    floor_info: str = ""
    build_year: Optional[int] = None
    building_type: str = ""
    tax_status: str = ""                     # 满五唯一等 tag
    follow_count: Optional[int] = None
    follow_text: str = ""                    # 原始 followInfo 文本
    days_on_market: Optional[int] = None
    tags: str = ""                           # 其余 tag, 用 ; 连接
    crawl_ts: str = ""


# ---------------------------------------------------------------------------
# followInfo 解析：文本 -> (follow_count, days_on_market)
# ---------------------------------------------------------------------------

_FOLLOW_RE = re.compile(r"(\d+)\s*人关注")
_DAYS_RE = re.compile(r"(\d+)\s*天以前发布")
_MONTHS_RE = re.compile(r"(\d+)\s*个月以前发布")
_YEARS_RE = re.compile(r"(\d+)\s*年前发布")


def parse_follow_info(text: str) -> tuple[Optional[int], Optional[int]]:
    """把 followInfo 文本解析为 (关注数, 上架天数)。

    支持的实测样例:
        "14人关注 / 1个月以前发布"  -> (14, 30)
        "7人关注 / 25天以前发布"    -> (7, 25)
        "0人关注 / 3天以前发布"     -> (0, 3)
        "1人关注 / 今天发布"        -> (1, 0)
        "3人关注 / 昨天发布"        -> (3, 1)
        "5人关注 / 1年前发布"       -> (5, 365)

    Args:
        text: followInfo 原始文本。

    Returns:
        (follow_count, days_on_market)；任一部分解析失败返回 None。
    """
    text = unescape(text).strip()
    follow_count: Optional[int] = None
    days: Optional[int] = None

    m = _FOLLOW_RE.search(text)
    if m:
        follow_count = int(m.group(1))

    if "今天" in text or "刚刚" in text:
        days = 0
    elif "昨天" in text:
        days = 1
    else:
        m = _DAYS_RE.search(text)
        if m:
            days = int(m.group(1))
        else:
            m = _MONTHS_RE.search(text)
            if m:
                days = int(m.group(1)) * 30
            else:
                m = _YEARS_RE.search(text)
                if m:
                    days = int(m.group(1)) * 365
    return follow_count, days


# ---------------------------------------------------------------------------
# houseInfo 解析
# ---------------------------------------------------------------------------

_BUILD_YEAR_RE = re.compile(r"(\d{4})\s*年")
_FLOOR_RE = re.compile(r"^(.+?)(?:\(共(\d+)层\))?$")


@dataclass
class _HouseInfo:
    layout: str = ""
    area: Optional[float] = None
    orientation: str = ""
    fitment: str = ""
    floor_info: str = ""
    build_year: Optional[int] = None
    building_type: str = ""


def parse_house_info(text: str) -> _HouseInfo:
    """解析 houseInfo 文本。

    实测格式（按 " | " 分割，部分段缺失）:
        "1室1厅 | 43.56平米 | 南 | 其他 | 中楼层(共16层)  | 塔楼"
        "2室1厅 | 90.38平米 | 南 北 | 其他 | 底层(共10层) | 2014年 | 板楼"
        "3室1厅 | 87.41平米 | 南 北 | 其他 | 6层 | 1986年 | 板楼"
        "1室1厅 | 58.48平米 | 南 | 精装 | 低楼层(共18层)  | 暂无数据"

    解析策略：先按段提取前5段（户型/面积/朝向/装修/楼层），
    建成年代与楼型用正则从全文兜底，避免段数不固定导致错位。
    """
    info = _HouseInfo()
    parts = [p.strip() for p in text.split("|")]
    if len(parts) >= 1:
        info.layout = parts[0]
    if len(parts) >= 2:
        m = re.search(r"([\d.]+)\s*平米", parts[1])
        if m:
            try:
                info.area = float(m.group(1))
            except ValueError:
                info.area = None
    if len(parts) >= 3:
        info.orientation = parts[2]
    if len(parts) >= 4:
        info.fitment = parts[3]
    if len(parts) >= 5:
        info.floor_info = parts[4]

    m = _BUILD_YEAR_RE.search(text)
    if m:
        year = int(m.group(1))
        if 1900 <= year <= date.today().year:
            info.build_year = year

    # 楼型：最后一段且不是年代/暂无数据
    if len(parts) >= 6:
        tail = parts[-1]
        if not _BUILD_YEAR_RE.search(tail) and tail not in ("暂无数据",):
            info.building_type = tail
    return info


# ---------------------------------------------------------------------------
# HTML 提取（正则 + html.parser 双轨：优先正则，依赖结构实测稳定）
# ---------------------------------------------------------------------------

_LI_RE = re.compile(
    r'<li class="clear LOGVIEWDATA LOGCLICKDATA".*?</li>', re.S
)
_TITLE_A_RE = re.compile(
    r'<div class="title"><a[^>]*href="([^"]+)"[^>]*data-housecode="(\d+)"[^>]*>(.*?)</a>',
    re.S,
)
_POSITION_RE = re.compile(
    r'<div class="positionInfo">.*?<a[^>]*data-el="region"[^>]*>(.*?)</a>\s*-\s*<a[^>]*>(.*?)</a>',
    re.S,
)
_HOUSEINFO_RE = re.compile(
    r'<div class="houseInfo"><span class="houseIcon"></span>(.*?)</div>', re.S
)
_FOLLOWINFO_RE = re.compile(
    r'<div class="followInfo"><span class="starIcon"></span>(.*?)</div>', re.S
)
_TAG_RE = re.compile(r'<div class="tag">(.*?)</div>', re.S)
_TAG_SPAN_RE = re.compile(r'<span[^>]*>(.*?)</span>', re.S)
_TOTAL_PRICE_RE = re.compile(
    r'<div class="totalPrice totalPrice2">.*?<span[^>]*>([\d.]+)</span>', re.S
)
_UNIT_PRICE_RE = re.compile(
    r'<div class="unitPrice"[^>]*data-price="(\d+)"', re.S
)
_PAGE_DATA_RE = re.compile(r"page-data='([^']+)'")

_TAX_KEYWORDS = ("满五年", "满两年", "满五唯一", "房本满五年", "房本满两年")


def _strip_tags(fragment: str) -> str:
    return unescape(re.sub(r"<[^>]+>", "", fragment)).strip()


def parse_listing_page(html: str, city: str) -> list[ListingRecord]:
    """解析一页挂牌列表 HTML，返回 ListingRecord 列表。"""
    records: list[ListingRecord] = []
    crawl_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    for li in _LI_RE.findall(html):
        rec = ListingRecord(hhid="", city=city, title="", link="", crawl_ts=crawl_ts)

        m = _TITLE_A_RE.search(li)
        if not m:
            continue  # 无标题的卡片（广告位等）跳过
        rec.link = m.group(1)
        rec.hhid = m.group(2)
        rec.title = _strip_tags(m.group(3))

        m = _POSITION_RE.search(li)
        if m:
            rec.community = _strip_tags(m.group(1))
            rec.bizcircle = _strip_tags(m.group(2))
            rec.district = BIZCIRCLE_TO_DISTRICT.get(city, {}).get(rec.bizcircle, "")

        m = _HOUSEINFO_RE.search(li)
        if m:
            hi = parse_house_info(_strip_tags(m.group(1)))
            rec.layout = hi.layout
            rec.area = hi.area
            rec.orientation = hi.orientation
            rec.fitment = hi.fitment
            rec.floor_info = hi.floor_info
            rec.build_year = hi.build_year
            rec.building_type = hi.building_type

        m = _FOLLOWINFO_RE.search(li)
        if m:
            rec.follow_text = _strip_tags(m.group(1))
            rec.follow_count, rec.days_on_market = parse_follow_info(rec.follow_text)

        m = _TAG_RE.search(li)
        if m:
            tags = [_strip_tags(t) for t in _TAG_SPAN_RE.findall(m.group(1))]
            tax_tags = [t for t in tags if any(k in t for k in _TAX_KEYWORDS)]
            rec.tax_status = ";".join(tax_tags)
            rec.tags = ";".join(t for t in tags if t not in tax_tags)

        m = _TOTAL_PRICE_RE.search(li)
        if m:
            try:
                rec.total_price = float(m.group(1))
            except ValueError:
                pass

        m = _UNIT_PRICE_RE.search(li)
        if m:
            try:
                rec.unit_price = float(m.group(1))
            except ValueError:
                pass

        records.append(rec)
    return records


def parse_total_pages(html: str) -> int:
    """从 page-data 提取总页数，失败返回 1。"""
    m = _PAGE_DATA_RE.search(html)
    if not m:
        return 1
    try:
        import json

        return int(json.loads(m.group(1)).get("totalPage", 1))
    except (ValueError, AttributeError):
        return 1


# ---------------------------------------------------------------------------
# HTTP 抓取
# ---------------------------------------------------------------------------


def fetch_page(url: str, max_retry: int = RETRY_TIMES) -> str:
    """带 UA 轮换与重试的 HTTP GET，返回 HTML 文本。

    Raises:
        CaptchaBlockedError: 被重定向到验证码页（此时重试无意义）。
        RuntimeError: 其他原因重试耗尽。
    """
    opener = urllib.request.build_opener(_NoRedirectHandler)
    last_err: Optional[Exception] = None
    for attempt in range(1, max_retry + 1):
        try:
            req = urllib.request.Request(
                url,
                headers={
                    "User-Agent": random.choice(USER_AGENTS),
                    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,*/*;q=0.8",
                    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
                    "Referer": url.rsplit("/", 2)[0] + "/",
                },
            )
            with opener.open(req, timeout=30) as resp:
                charset = resp.headers.get_content_charset() or "utf-8"
                body = resp.read().decode(charset, errors="replace")
                if "captcha" in body[:2000] and "hip.lianjia.com" in body[:5000]:
                    raise CaptchaBlockedError(f"captcha page content at {url}")
                return body
        except CaptchaBlockedError:
            raise
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError) as e:
            last_err = e
            logging.warning("fetch %s attempt %d failed: %s", url, attempt, e)
            if attempt < max_retry:
                time.sleep(RETRY_BACKOFF_SEC * attempt + random.uniform(0, 2))
    raise RuntimeError(f"fetch failed after {max_retry} retries: {url}: {last_err}")


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------


def crawl_city(city: str, max_pages: int, out_dir: Path,
               delay_range: tuple[float, float] = (1.0, 3.0)) -> tuple[Path, str]:
    """抓取某城市挂牌列表，落盘原始 CSV。

    Args:
        city: 'bj' 或 'sh'。
        max_pages: 最大抓取页数（链家列表页上限 100 页）。
        out_dir: 原始 CSV 输出根目录，实际写到 out_dir/{city}/{date}.csv。
        delay_range: 每页之间的随机延时区间（秒）。

    Returns:
        (落盘 CSV 路径, status)。status 为 'success'（抓满目标页数）或
        'partial'（中途被 captcha 拦截或部分页失败）。
    """
    if city not in CITY_HOSTS:
        raise ValueError(f"unsupported city: {city}, expect one of {list(CITY_HOSTS)}")

    base = CITY_HOSTS[city]
    snapshot_date = date.today().isoformat()

    # 第一页：同时拿 totalPage
    first_url = f"{base}pg1/"
    logging.info("[%s] fetch page 1: %s", city, first_url)
    html = fetch_page(first_url)
    total_pages = min(parse_total_pages(html), 100)
    target_pages = min(max_pages, total_pages)
    all_records = parse_listing_page(html, city)
    logging.info("[%s] totalPage=%d, will crawl %d page(s); page1 got %d records",
                 city, total_pages, target_pages, len(all_records))

    status = "success"
    for page in range(2, target_pages + 1):
        time.sleep(random.uniform(*delay_range))
        url = f"{base}pg{page}/"
        logging.info("[%s] fetch page %d/%d", city, page, target_pages)
        try:
            html = fetch_page(url)
        except CaptchaBlockedError as e:
            logging.warning("[%s] page %d blocked by captcha, stop paging: %s",
                            city, page, e)
            status = "partial"
            break
        except RuntimeError as e:
            logging.error("[%s] page %d failed after retries, skip: %s", city, page, e)
            status = "partial"
            continue
        records = parse_listing_page(html, city)
        if not records:
            # 结构异常（如被改版）也视为 partial，避免静默丢页
            logging.warning("[%s] page %d parsed 0 records, stop paging", city, page)
            status = "partial"
            break
        logging.info("[%s] page %d got %d records", city, page, len(records))
        all_records.extend(records)

    # 按 hhid 去重（列表页偶尔会重复推荐）
    seen: set[str] = set()
    deduped: list[ListingRecord] = []
    for r in all_records:
        if r.hhid and r.hhid not in seen:
            seen.add(r.hhid)
            deduped.append(r)

    out_path = out_dir / city / f"{snapshot_date}.csv"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = list(ListingRecord.__dataclass_fields__)
    with out_path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for r in deduped:
            writer.writerow(asdict(r))

    logging.info("[%s] wrote %d records -> %s (status=%s)", city, len(deduped), out_path, status)
    return out_path, status


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="链家挂牌快照爬虫")
    parser.add_argument("--city", required=True, choices=sorted(CITY_HOSTS), help="城市代码")
    parser.add_argument("--max-pages", type=int, default=1, help="最大抓取页数（每页约30条）")
    parser.add_argument("--out-dir", type=Path, default=Path("data/raw"), help="原始CSV输出目录")
    parser.add_argument("--delay-min", type=float, default=1.0, help="页间最小延时（秒）")
    parser.add_argument("--delay-max", type=float, default=3.0, help="页间最大延时（秒）")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )

    path, status = crawl_city(
        city=args.city,
        max_pages=args.max_pages,
        out_dir=args.out_dir,
        delay_range=(args.delay_min, args.delay_max),
    )
    print(f"OK: {path} (status={status})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
