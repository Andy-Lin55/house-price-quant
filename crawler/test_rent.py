#!/usr/bin/env python3
"""租房爬虫冒烟测试 — 真实抓北京租房首页第 1 页，验证解析正确性。

断言（真实抓取，不 mock）：
    - HTTP 200 且解析出 ≥10 条记录
    - rent_price 解析成功率 ≥ 80%，且数值落在合理区间（500-100000 元/月）
    - layout / area 解析成功率 ≥ 80%
    - hhid 非空且无重复
    - 打印 5 条样本供人工核对

用法:
    uv run python crawler/test_rent.py
"""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "crawler"))

from lianjia_rent import (  # noqa: E402
    CITY_HOSTS,
    _build_opener,
    fetch_page,
    parse_rent_page,
)

RENT_MIN, RENT_MAX = 500.0, 100000.0


def main() -> int:
    city = "bj"
    url = CITY_HOSTS[city]
    print(f"[smoke] fetching {url}")
    opener = _build_opener()
    html = fetch_page(url, opener)
    assert len(html) > 10000, f"html too small: {len(html)}"

    records = parse_rent_page(html, city)
    n = len(records)
    print(f"[smoke] parsed {n} records")
    assert n >= 10, f"expected >=10 records, got {n}"

    # hhid 非空且唯一
    hhids = [r.hhid for r in records]
    assert all(hhids), "empty hhid found"
    assert len(set(hhids)) == len(hhids), "duplicate hhid found"

    # rent_price 解析率与合理性
    prices = [r.rent_price for r in records if r.rent_price is not None]
    price_rate = len(prices) / n
    print(f"[smoke] rent_price parse rate: {price_rate:.1%} ({len(prices)}/{n})")
    assert price_rate >= 0.8, f"rent_price parse rate too low: {price_rate:.1%}"
    bad = [p for p in prices if not (RENT_MIN <= p <= RENT_MAX)]
    assert not bad, f"out-of-range rent_price: {bad}"
    print(f"[smoke] rent_price range: {min(prices):.0f} ~ {max(prices):.0f} 元/月")

    # layout / area 解析率
    layout_rate = sum(1 for r in records if r.layout) / n
    area_rate = sum(1 for r in records if r.area is not None) / n
    print(f"[smoke] layout rate: {layout_rate:.1%}, area rate: {area_rate:.1%}")
    assert layout_rate >= 0.8, f"layout parse rate too low: {layout_rate:.1%}"
    assert area_rate >= 0.8, f"area parse rate too low: {area_rate:.1%}"

    # 样本打印
    print("\n[smoke] sample records:")
    for r in records[:5]:
        print(f"  {r.hhid}  {r.rent_price}元/月  {r.layout}  {r.area}㎡  "
              f"{r.district}-{r.bizcircle}-{r.community}  {r.rent_type}")

    print("\n[smoke] ALL ASSERTIONS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
