#!/usr/bin/env python3
"""冒烟测试：真实抓取北京挂牌第1页，验证字段完整性与 followInfo 解析。

运行:
    python crawler/test_snapshot.py

断言:
    - 真实 HTTP 200，且解析出 >= 20 条记录（链家每页约30条）
    - 必填字段非空：hhid / title / link / total_price / unit_price
    - followInfo 解析成功率 >= 90%（follow_count 与 days_on_market 均非 None）
    - days_on_market 取值合理（0 <= d <= 3650）
    - 打印 3 条样本供人工核对
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from lianjia_snapshot import (  # noqa: E402
    CITY_HOSTS,
    fetch_page,
    parse_follow_info,
    parse_house_info,
    parse_listing_page,
    parse_total_pages,
    ListingRecord,
)

MIN_RECORDS = 20
FOLLOW_PARSE_MIN_RATE = 0.90


def _check_unit_parsers() -> None:
    """纯函数单元级断言（不依赖网络）。"""
    # followInfo
    assert parse_follow_info("14人关注 / 1个月以前发布") == (14, 30)
    assert parse_follow_info("7人关注 / 25天以前发布") == (7, 25)
    assert parse_follow_info("0人关注 / 3天以前发布") == (0, 3)
    assert parse_follow_info("1人关注 / 今天发布") == (1, 0)
    assert parse_follow_info("3人关注 / 昨天发布") == (3, 1)
    assert parse_follow_info("5人关注 / 1年前发布") == (5, 365)
    assert parse_follow_info("12人关注 / 2个月以前发布") == (12, 60)

    # houseInfo
    hi = parse_house_info("2室1厅 | 90.38平米 | 南 北 | 其他 | 底层(共10层) | 2014年 | 板楼")
    assert hi.layout == "2室1厅" and hi.area == 90.38 and hi.build_year == 2014
    assert hi.floor_info == "底层(共10层)" and hi.building_type == "板楼"

    hi2 = parse_house_info("1室1厅 | 43.56平米 | 南 | 其他 | 中楼层(共16层)  | 塔楼")
    assert hi2.area == 43.56 and hi2.build_year is None and hi2.building_type == "塔楼"

    hi3 = parse_house_info("3室1厅 | 87.41平米 | 南 北 | 其他 | 6层 | 1986年 | 板楼")
    assert hi3.floor_info == "6层" and hi3.build_year == 1986

    print("[unit] parse_follow_info / parse_house_info: all assertions passed")


def run_smoke() -> int:
    """真实抓取 + 字段完整性校验。返回 0 表示通过。"""
    _check_unit_parsers()

    url = f"{CITY_HOSTS['bj']}pg1/"
    print(f"[smoke] fetching {url} (real HTTP) ...")
    html = fetch_page(url)
    assert len(html) > 50_000, f"html too short ({len(html)} bytes), possibly blocked"

    total_pages = parse_total_pages(html)
    print(f"[smoke] totalPage={total_pages}")

    records: list[ListingRecord] = parse_listing_page(html, "bj")
    print(f"[smoke] parsed {len(records)} records from page 1")
    assert len(records) >= MIN_RECORDS, f"too few records: {len(records)}"

    # --- 字段完整性 ---
    missing_required = [
        r.hhid for r in records
        if not (r.hhid and r.title and r.link and r.total_price and r.unit_price)
    ]
    assert not missing_required, f"required fields missing for hhids: {missing_required[:5]}"

    # --- followInfo 解析成功率 ---
    follow_ok = sum(
        r.follow_count is not None and r.days_on_market is not None for r in records
    )
    rate = follow_ok / len(records)
    print(f"[smoke] followInfo parse success: {follow_ok}/{len(records)} = {rate:.1%}")
    assert rate >= FOLLOW_PARSE_MIN_RATE, f"followInfo parse rate {rate:.1%} < 90%"

    # --- 数值合理性 ---
    for r in records:
        if r.days_on_market is not None:
            assert 0 <= r.days_on_market <= 3650, f"days_on_market out of range: {r}"
        if r.follow_count is not None:
            assert r.follow_count >= 0, f"negative follow_count: {r}"
        if r.total_price is not None:
            assert 1 <= r.total_price <= 100_000, f"total_price out of range: {r}"

    # --- 打印样本 ---
    print("\n===== 样本（前3条） =====")
    for r in records[:3]:
        print(
            f"  hhid={r.hhid} | {r.title[:28]}...\n"
            f"    community={r.community} bizcircle={r.bizcircle} district={r.district}\n"
            f"    price: total={r.total_price}万 unit={r.unit_price}元/平 | "
            f"{r.layout} {r.area}平 {r.orientation} {r.fitment}\n"
            f"    floor={r.floor_info} build_year={r.build_year} type={r.building_type}\n"
            f"    follow: raw='{r.follow_text}' -> count={r.follow_count}, "
            f"days_on_market={r.days_on_market}\n"
            f"    tax={r.tax_status or '-'} tags={r.tags or '-'}"
        )

    # --- 汇总统计 ---
    with_year = sum(r.build_year is not None for r in records)
    with_district = sum(bool(r.district) for r in records)
    doms = [r.days_on_market for r in records if r.days_on_market is not None]
    follows = [r.follow_count for r in records if r.follow_count is not None]
    print("\n===== 汇总 =====")
    print(f"  build_year 覆盖率: {with_year}/{len(records)}")
    print(f"  district 覆盖率:   {with_district}/{len(records)}")
    if doms:
        print(f"  days_on_market: min={min(doms)} max={max(doms)} "
              f"avg={sum(doms)/len(doms):.1f}")
    if follows:
        print(f"  follow_count:   min={min(follows)} max={max(follows)} "
              f"avg={sum(follows)/len(follows):.1f}")

    print("\n[smoke] ALL PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(run_smoke())
