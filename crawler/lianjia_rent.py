#!/usr/bin/env python3
"""链家租房挂牌爬虫 — 租金回报率价值因子数据端。

策略（2026-10-10 实测修正）：
    链家租房频道匿名访问的真实边界：
      - ✅ /zufang/            裸首页 HTTP 200，约 30 条（每城稳定基线）
      - ❌ /zufang/pg1|pg2…    302 → clogin.lianjia.com（登录门禁，非 captcha）
      - ❌ /zufang/rp{N}/      价格筛选页，302 → 登录
      - ❌ /zufang/l{N}/       户型筛选页，302 → 登录
      - ❌ /zufang/{bizcircle_slug}/  板块页，302 → 登录
      - ❌ 带 Cookie / Referer / 移动 UA 均不改变结果（服务端按会话信誉判定）

    因此本期实现：
      1. 基线切片（slice_key="home"）：每城裸首页，必抓，保证 ≥30 条/城。
      2. 多维切片（板块 × 价位 × 户型）：完整实现切片生成与抓取流程，
         每个切片如实抓第 1 页；命中 302 则跳过并写入 meta_rent_slice_log，
         不静默失败。当前匿名态下预计全部被拦——这正是日志要记录的事实。
      3. --cookies-file 预留登录态注入：拿到登录 Cookie 后切片策略立即生效，
         覆盖量可跃升至 板块数×价位数×户型数×30 条。

用法:
    uv run python crawler/lianjia_rent.py --city bj                      # 基线+全切片
    uv run python crawler/lianjia_rent.py --city bj --max-slices 20      # 限制切片数
    uv run python crawler/lianjia_rent.py --city sh --baseline-only      # 只抓基线首页
    uv run python crawler/lianjia_rent.py --city bj --cookies-file c.txt # 登录态

输出:
    data/raw/{city}/rent_{YYYY-MM-DD}.csv        （原始快照 CSV）
    data/raw/{city}/rent_{YYYY-MM-DD}.slices.csv （切片抓取日志）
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
import http.cookiejar

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "crawler"))

# 复用挂牌爬虫的常量与工具（UA 池 / 板块→区映射）
from lianjia_snapshot import (  # noqa: E402
    USER_AGENTS,
    BIZCIRCLE_TO_DISTRICT,
)

# ---------------------------------------------------------------------------
# 异常与风控
# ---------------------------------------------------------------------------


class LoginRequiredError(RuntimeError):
    """链家租房风控：请求被 302 到登录页（clogin.lianjia.com）。

    与挂牌爬虫的 CaptchaBlockedError 不同：租房频道对**一切非裸首页**的
    匿名请求直接要求登录（服务端网关按会话信誉判定），重试/换 UA 无效。
    """


class CaptchaBlockedError(RuntimeError):
    """被重定向到验证码页（hip.lianjia.com/captcha）。"""


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """拦截 301/302/303/307，区分 login / captcha / 其他重定向。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D102
        if "captcha" in newurl or "hip.lianjia.com" in newurl:
            raise CaptchaBlockedError(newurl)
        if "clogin.lianjia.com" in newurl or "/login" in newurl:
            raise LoginRequiredError(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------

CITY_HOSTS: dict[str, str] = {
    "bj": "https://bj.lianjia.com/zufang/",
    "sh": "https://sh.lianjia.com/zufang/",
}

RETRY_TIMES = 2                # 302 类重试无意义，仅对网络错误重试
RETRY_BACKOFF_SEC = 4.0

# 价位段筛选（链家租房官方档位）
PRICE_SEGMENTS: dict[str, str] = {
    "rp1": "≤2000",
    "rp2": "2000-3000",
    "rp3": "3000-4000",
    "rp4": "4000-5000",
    "rp5": "5000-6000",
    "rp6": "6000-8000",
    "rp7": "8000-20000",
    "rp8": "≥20000",
}

# 户型筛选
LAYOUT_SEGMENTS: dict[str, str] = {
    "l0": "一居",
    "l1": "两居",
    "l2": "三居",
    "l3": "四居+",
}

# 板块 slug 清单（链家租房筛选 URL 使用拼音 slug，如 /zufang/wangjing1/）。
# 匿名态下这些页面均 302 到登录页；此清单为登录态注入后即用的切片池。
# slug 来源：链家租房首页"按区域"筛选展开后的板块链接（与二手房 slug 体系一致）。
BIZCIRCLE_SLUGS: dict[str, list[tuple[str, str]]] = {
    "bj": [
        # (slug, 中文名) —— 覆盖 BIZCIRCLE_TO_DISTRICT["bj"] 中的主要板块
        ("wangjing1", "望京"), ("sanlitun", "三里屯"), ("zhongguancun1", "中关村"),
        ("wudaokou", "五道口"), ("shuangyushu", "双榆树"), ("shangdi", "上地"),
        ("xierqi", "西二旗"), ("qinghe", "清河"), ("wanliu", "万柳"),
        ("baiziwan", "百子湾"), ("shuangjing", "双井"), ("guomao", "国贸"),
        ("chaoqing", "朝青"), ("changying", "常营"), ("yayuncun", "亚运村"),
        ("jiuxianqiao", "酒仙桥"), ("sanyuanqiao", "三元桥"), ("taiyanggong", "太阳宫"),
        ("jinsong1", "劲松"), ("panjiayuan1", "潘家园"), ("tuanjiehu", "团结湖"),
        ("gongti", "工体"), ("hujialou", "呼家楼"), ("dongba", "东坝"),
        ("jinrongjie", "金融街"), ("xizhimen", "西直门"), ("fuchengmen", "阜成门"),
        ("malianbao", "马连道"), ("changchunjie", "长椿街"), ("niujie", "牛街"),
        ("hepingli", "和平里"), ("andongmen", "安定门"), ("dongzhimen", "东直门"),
        ("chongwenmen", "崇文门"), ("guangqumen", "广渠门"),
        ("fangzhuang", "方庄"), ("jiaomen1", "角门"), ("majiabu1", "马家堡"),
        ("caoqiao", "草桥"), ("lize", "丽泽"), ("liuliqiao1", "六里桥"),
        ("lugu1", "鲁谷"), ("bajiao1", "八角"), ("pingguoyuan1", "苹果园"),
        ("gucheng1", "古城"),
        ("huilongguan", "回龙观"), ("tiantongyuan", "天通苑"), ("huoying", "霍营"),
        ("lishuiqiao", "立水桥"), ("shahe", "沙河"),
        ("yizhuang", "亦庄"), ("jiugong", "旧宫"), ("xihongmen", "西红门"),
        ("huangcun", "黄村"), ("zaoyuan", "枣园"),
        ("liyuan1", "梨园"), ("jiukeshu", "九棵树"), ("beiyuan1", "北苑"),
        ("wuyihuayuan", "武夷花园"), ("guoyuan", "果园"),
        ("shunyi", "顺义"), ("houshayu", "后沙峪"),
        ("fangshan", "房山"), ("changyang", "长阳"), ("liangxiang1", "良乡"),
        ("mentougou", "门头沟"),
    ],
    "sh": [
        ("lujiazui", "陆家嘴"), ("zhangjiang", "张江"), ("jinqiao", "金桥"),
        ("sanlin", "三林"), ("beicai", "北蔡"), ("huamu", "花木"),
        ("tangqiao", "塘桥"), ("yangjing", "洋泾"), ("zhoupu", "周浦"),
        ("kangqiao", "康桥"), ("chuansha", "川沙"), ("tangzhen", "唐镇"),
        ("renminguangchang", "人民广场"), ("waitan", "外滩"),
        ("nanjingdonglu", "南京东路"), ("laoximen", "老西门"),
        ("xintiandi", "新天地"), ("huaizhonglu", "淮海中路"),
        ("xujiahui", "徐家汇"), ("caohejing", "漕河泾"), ("tianlin", "田林"),
        ("longhua4", "龙华"), ("hengshanlu", "衡山路"),
        ("zhongshangongyuan", "中山公园"), ("hongqiao", "虹桥"),
        ("gubei", "古北"), ("tianshan", "天山"), ("beixinjing", "北新泾"),
        ("jingansi", "静安寺"), ("nanjingxilu", "南京西路"),
        ("caojiadu", "曹家渡"), ("daning", "大宁"), ("pengpu", "彭浦"),
        ("wujiaochang", "五角场"), ("anshan", "鞍山"), ("kongjianglu", "控江路"),
        ("xinjiangwancheng", "新江湾城"), ("zhongyuan1", "中原"),
        ("hongkouzuqiuchang", "虹口足球场"), ("sichuanbeilu", "四川北路"),
        ("liangcheng", "凉城"), ("quyang", "曲阳"), ("beibwaitan", "北外滩"),
        ("changshoulu", "长寿路"), ("caoyang", "曹杨"), ("changfeng", "长风"),
        ("zhenru", "真如"), ("wanli", "万里"), ("taopu", "桃浦"),
        ("xinzhuang", "莘庄"), ("qibao", "七宝"), ("gumei", "古美"),
        ("longbai", "龙柏"), ("chunshen", "春申"), ("zhuanqiao", "颛桥"),
        ("gongkang", "共康"), ("dahua", "大华"), ("gucun", "顾村"),
        ("yanghang", "杨行"), ("songnan", "淞南"),
        ("jiading", "嘉定"), ("anting", "安亭"), ("jiangqiao", "江桥"),
        ("nanxiang", "南翔"), ("jiadingxincheng", "嘉定新城"),
        ("songjiang", "松江"), ("jiuting", "九亭"), ("sijing", "泗泾"),
        ("sheshan", "佘山"), ("songjiangdaxuecheng", "松江大学城"),
        ("qingpu", "青浦"), ("xujing", "徐泾"), ("zhaoxiang", "赵巷"),
        ("fengxian", "奉贤"), ("nanqiao", "南桥"), ("jinshan", "金山"),
    ],
}

# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------


@dataclass
class RentRecord:
    """一条租房挂牌快照的原始记录。"""

    hhid: str
    city: str
    title: str
    link: str
    community: str = ""
    bizcircle: str = ""
    district: str = ""
    rent_price: Optional[float] = None      # 元/月
    layout: str = ""                        # 2室1厅1卫
    area: Optional[float] = None            # 平
    orientation: str = ""
    floor: str = ""                         # 中楼层（18层）
    rent_type: str = ""                     # 整租/合租（标题前缀）
    crawl_ts: str = ""


@dataclass
class SliceResult:
    """一个切片的抓取结果（写入 .slices.csv 与 meta_rent_slice_log）。"""

    slice_key: str
    url: str
    http_status: int = 0
    records: int = 0
    blocked: int = 0
    block_target: str = ""
    error: str = ""

# ---------------------------------------------------------------------------
# HTML 解析
# ---------------------------------------------------------------------------

_ITEM_RE = re.compile(
    r'<div\s+class="content__list--item"[^>]*data-house_code="([^"]+)"[^>]*>(.*?)'
    r'(?=<div\s+class="content__list--item"|<div[^>]*class="content__pg"|</body)',
    re.S,
)
_TITLE_RE = re.compile(
    r'<p class="content__list--item--title[^"]*"[^>]*>\s*<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
    re.S,
)
_DES_RE = re.compile(
    r'<p class="content__list--item--des"[^>]*>(.*?)</p>', re.S
)
_DES_DIST_BIZ_RE = re.compile(
    r'href="/zufang/[^"]*/"[^>]*>([^<]+)</a>\s*-\s*<a href="/zufang/[^"]*/"[^>]*>([^<]+)</a>\s*-\s*<a[^>]*>([^<]+)</a>',
    re.S,
)
_AREA_RE = re.compile(r"([\d.]+)\s*㎡")
_FLOOR_RE = re.compile(r'<span class="hide">\s*<i>/</i>\s*(.*?)\s*</span>', re.S)
_PRICE_RE = re.compile(
    r'<span class="content__list--item-price"[^>]*>\s*<em>([\d.]+)(?:\s*-\s*([\d.]+))?</em>', re.S
)
_LAYOUT_FROM_TITLE_RE = re.compile(r"(\d室\d厅(?:\d卫)?)")

# 兜底：des 中的户型文本 "2室1厅1卫"
_LAYOUT_FROM_DES_RE = re.compile(r"(\d室\d厅\d卫|\d室\d厅)")

_RENT_TYPE_PREFIX = ("整租", "合租")


def _strip_tags(fragment: str) -> str:
    return unescape(re.sub(r"<[^>]+>", "", fragment)).strip()


def _norm_space(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def parse_rent_page(html: str, city: str) -> list[RentRecord]:
    """解析一页租房列表 HTML，返回 RentRecord 列表。

    实测结构（2026-10-10，bj/zufang/ 首页）：
      - 每个房源一个 <div class="content__list--item" data-house_code="BJ...">
      - 标题 <p class="content__list--item--title">：<a>整租·小区 户型 朝向</a>
      - 描述 <p class="content__list--item--des">：区-板块-小区 / 面积㎡ / 朝向 / 户型 / 楼层
      - 价格 <span class="content__list--item-price"><em>30000</em> 元/月</span>
    """
    records: list[RentRecord] = []
    crawl_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    for hhid, frag in _ITEM_RE.findall(html):
        rec = RentRecord(hhid=hhid.strip(), city=city, title="", link="", crawl_ts=crawl_ts)

        m = _TITLE_RE.search(frag)
        if not m:
            continue
        rec.link = m.group(1).strip()
        title = _norm_space(_strip_tags(m.group(2)))
        rec.title = title
        # 标题前缀 整租/合租
        for prefix in _RENT_TYPE_PREFIX:
            if title.startswith(prefix):
                rec.rent_type = prefix
                break

        m = _DES_RE.search(frag)
        if m:
            des_html = m.group(1)
            des_text = _norm_space(_strip_tags(des_html))

            # 区-板块-小区（从 des 中的三个 <a> 提取）
            mdb = _DES_DIST_BIZ_RE.search(des_html)
            if mdb:
                rec.district = _strip_tags(mdb.group(1))
                rec.bizcircle = _strip_tags(mdb.group(2))
                rec.community = _strip_tags(mdb.group(3))

            # 面积
            ma = _AREA_RE.search(des_text)
            if ma:
                try:
                    rec.area = float(ma.group(1))
                except ValueError:
                    pass

            # 户型：优先 des 中的 "2室1厅1卫"，兜底标题
            ml = _LAYOUT_FROM_DES_RE.search(des_text)
            if ml:
                rec.layout = ml.group(1)
            else:
                ml = _LAYOUT_FROM_TITLE_RE.search(title)
                if ml:
                    rec.layout = ml.group(1)

            # 朝向：des 中 面积㎡ / 之后、户型 之前的段
            mo = re.search(r"㎡\s*/\s*([^/]+?)\s*/", des_text)
            if mo:
                rec.orientation = mo.group(1).strip()

            # 楼层：<span class="hide"><i>/</i> 低楼层 （15层） </span>
            mf = _FLOOR_RE.search(des_html)
            if mf:
                rec.floor = _norm_space(_strip_tags(mf.group(1)))

        m = _PRICE_RE.search(frag)
        if m:
            try:
                lo = float(m.group(1))
                # 公寓类房源价格为区间（如 3143-3174），取中点
                hi = float(m.group(2)) if m.group(2) else None
                rec.rent_price = round((lo + hi) / 2.0, 1) if hi is not None else lo
            except ValueError:
                pass

        # district 兜底（板块→区映射）
        if not rec.district and rec.bizcircle:
            rec.district = BIZCIRCLE_TO_DISTRICT.get(city, {}).get(rec.bizcircle, "")

        records.append(rec)
    return records

# ---------------------------------------------------------------------------
# HTTP 抓取
# ---------------------------------------------------------------------------


def _build_opener(cookies_file: Optional[Path] = None) -> urllib.request.OpenerDirector:
    """构建 opener；若提供 cookies-file（Netscape 格式）则注入登录态。"""
    handlers: list = [_NoRedirectHandler]
    if cookies_file and cookies_file.is_file():
        cj = http.cookiejar.MozillaCookieJar(str(cookies_file))
        try:
            cj.load(ignore_discard=True, ignore_expires=True)
            handlers.append(urllib.request.HTTPCookieProcessor(cj))
            logging.info("loaded %d cookies from %s", len(cj), cookies_file)
        except Exception as e:  # noqa: BLE001
            logging.warning("failed to load cookies file %s: %s", cookies_file, e)
    return urllib.request.build_opener(*handlers)


def fetch_page(url: str, opener: urllib.request.OpenerDirector,
               referer: Optional[str] = None, max_retry: int = RETRY_TIMES) -> str:
    """带 UA 轮换与重试的 HTTP GET，返回 HTML 文本。

    Raises:
        LoginRequiredError: 302 到登录页（租房筛选/翻页的典型响应）。
        CaptchaBlockedError: 302 到验证码页。
        RuntimeError: 其他原因重试耗尽。
    """
    last_err: Optional[Exception] = None
    for attempt in range(1, max_retry + 1):
        try:
            headers = {
                "User-Agent": random.choice(USER_AGENTS),
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,*/*;q=0.8",
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            }
            if referer:
                headers["Referer"] = referer
            req = urllib.request.Request(url, headers=headers)
            with opener.open(req, timeout=30) as resp:
                charset = resp.headers.get_content_charset() or "utf-8"
                body = resp.read().decode(charset, errors="replace")
                head = body[:5000]
                if "captcha" in head and "hip.lianjia.com" in head:
                    raise CaptchaBlockedError(f"captcha page content at {url}")
                # 登录墙内容兜底检测（有些情况是 200 但返回登录引导页）
                if "clogin.lianjia.com" in head and "content__list--item" not in body:
                    raise LoginRequiredError(f"login wall content at {url}")
                return body
        except (LoginRequiredError, CaptchaBlockedError):
            raise
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError) as e:
            last_err = e
            logging.warning("fetch %s attempt %d failed: %s", url, attempt, e)
            if attempt < max_retry:
                time.sleep(RETRY_BACKOFF_SEC * attempt + random.uniform(0, 1.5))
    raise RuntimeError(f"fetch failed after {max_retry} retries: {url}: {last_err}")

# ---------------------------------------------------------------------------
# 切片生成
# ---------------------------------------------------------------------------


def build_slices(city: str, max_slices: Optional[int] = None,
                 baseline_only: bool = False) -> list[tuple[str, str]]:
    """生成切片列表 [(slice_key, url)]。

    第一个切片恒为基线首页（slice_key="home"）。
    后续切片为 板块 × 价位 × 户型 的笛卡尔积（按确定性顺序打乱以分散风控）。
    """
    base = CITY_HOSTS[city]
    slices: list[tuple[str, str]] = [("home", base)]
    if baseline_only:
        return slices

    combos: list[tuple[str, str]] = []
    for slug, _name in BIZCIRCLE_SLUGS.get(city, []):
        for rp in PRICE_SEGMENTS:
            for lay in LAYOUT_SEGMENTS:
                # 链家租房筛选组合 URL 形态：/zufang/{slug}/{lay}{rp}/
                # 实测组合筛选 URL 为 板块路径在前，户型+价格连写
                url = f"{base}{slug}/{lay}{rp}/"
                combos.append((f"{slug}/{lay}{rp}", url))

    # 确定性打乱：同一城市同一天顺序一致（便于复现），跨天不同
    rng = random.Random(f"{city}-{date.today().isoformat()}")
    rng.shuffle(combos)

    if max_slices is not None:
        combos = combos[: max(0, max_slices)]
    slices.extend(combos)
    return slices

# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------


def crawl_city(city: str, out_dir: Path, max_slices: Optional[int] = None,
               baseline_only: bool = False, cookies_file: Optional[Path] = None,
               delay_range: tuple[float, float] = (2.0, 4.0)) -> tuple[Path, Path, dict]:
    """抓取某城市租房列表（基线 + 多维切片），落盘原始 CSV 与切片日志。

    Returns:
        (主 CSV 路径, 切片日志 CSV 路径, 统计 dict)
    """
    if city not in CITY_HOSTS:
        raise ValueError(f"unsupported city: {city}")

    snapshot_date = date.today().isoformat()
    opener = _build_opener(cookies_file)
    slices = build_slices(city, max_slices=max_slices, baseline_only=baseline_only)

    logging.info("[%s] total slices to attempt: %d (baseline + %d filter slices)",
                 city, len(slices), len(slices) - 1)

    all_records: list[RentRecord] = []
    slice_results: list[SliceResult] = []
    stats = {
        "slices_attempted": 0,
        "slices_ok": 0,
        "slices_blocked_login": 0,
        "slices_blocked_captcha": 0,
        "slices_failed": 0,
    }

    for idx, (slice_key, url) in enumerate(slices):
        if idx > 0:
            time.sleep(random.uniform(*delay_range))
        stats["slices_attempted"] += 1
        res = SliceResult(slice_key=slice_key, url=url)
        logging.info("[%s] slice %d/%d [%s] %s", city, idx + 1, len(slices), slice_key, url)

        try:
            html = fetch_page(url, opener, referer=CITY_HOSTS[city])
            res.http_status = 200
        except LoginRequiredError as e:
            res.blocked = 1
            res.block_target = "login"
            res.error = str(e)[:200]
            stats["slices_blocked_login"] += 1
            logging.warning("[%s] slice [%s] blocked: login required", city, slice_key)
            slice_results.append(res)
            continue
        except CaptchaBlockedError as e:
            res.blocked = 1
            res.block_target = "captcha"
            res.error = str(e)[:200]
            stats["slices_blocked_captcha"] += 1
            logging.warning("[%s] slice [%s] blocked: captcha", city, slice_key)
            slice_results.append(res)
            continue
        except RuntimeError as e:
            res.error = str(e)[:200]
            stats["slices_failed"] += 1
            logging.error("[%s] slice [%s] failed: %s", city, slice_key, e)
            slice_results.append(res)
            continue

        records = parse_rent_page(html, city)
        res.records = len(records)
        stats["slices_ok"] += 1
        logging.info("[%s] slice [%s] got %d records", city, slice_key, len(records))
        all_records.extend(records)
        slice_results.append(res)

    # 按 hhid 去重（切片间房源可能重叠）
    seen: set[str] = set()
    deduped: list[RentRecord] = []
    for r in all_records:
        if r.hhid and r.hhid not in seen:
            seen.add(r.hhid)
            deduped.append(r)

    # 主 CSV
    out_path = out_dir / city / f"rent_{snapshot_date}.csv"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = list(RentRecord.__dataclass_fields__)
    with out_path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for r in deduped:
            writer.writerow(asdict(r))

    # 切片日志 CSV
    slice_path = out_dir / city / f"rent_{snapshot_date}.slices.csv"
    with slice_path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=list(SliceResult.__dataclass_fields__))
        writer.writeheader()
        for sr in slice_results:
            writer.writerow(asdict(sr))

    stats["raw_records"] = len(all_records)
    stats["deduped_records"] = len(deduped)
    stats["bizcircles_covered"] = len({r.bizcircle for r in deduped if r.bizcircle})
    stats["price_parse_ok"] = sum(1 for r in deduped if r.rent_price is not None)

    logging.info(
        "[%s] done: %d raw -> %d deduped, %d bizcircles, price_ok=%d; "
        "slices ok=%d login_blocked=%d captcha=%d failed=%d",
        city, stats["raw_records"], stats["deduped_records"],
        stats["bizcircles_covered"], stats["price_parse_ok"],
        stats["slices_ok"], stats["slices_blocked_login"],
        stats["slices_blocked_captcha"], stats["slices_failed"],
    )
    logging.info("[%s] wrote %s and %s", city, out_path, slice_path)
    return out_path, slice_path, stats


def main(argv=None):
    """Canonical rent CLI uses the same durable browser/store as sale listings.

    Old HTTP slicing helpers remain for historical code inspection only.
    """
    parser=argparse.ArgumentParser(description="本地租赁采集，人工验证与持久进度")
    parser.add_argument('--city',required=True,choices=['bj','sh'])
    parser.add_argument('--max-pages',type=int,default=10)
    parser.add_argument('--baseline-only',action='store_true')
    parser.add_argument('--run-id')
    parser.add_argument('--headless',action='store_true')
    parser.add_argument('--out-dir',type=Path,default=Path(__file__).resolve().parents[1]/'exports')
    parser.add_argument('--delay',type=float,default=45)
    a=parser.parse_args(argv)
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    from housequant.cli import main as local_main
    args=['--exports',str(a.out_dir),'crawl','--dataset','rent','--city',a.city,'--max-pages',str(1 if a.baseline_only else a.max_pages),'--delay',str(a.delay)]
    if a.run_id:args+=['--run-id',a.run_id]
    if a.headless:args.append('--headless')
    return local_main(args)


if __name__ == "__main__":
    sys.exit(main())
