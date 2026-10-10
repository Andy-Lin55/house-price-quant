#!/usr/bin/env python3
"""土地招拍挂爬虫冒烟测试（真实抓取，不 mock）。

验证：
1. 北京规自委接口真实返回土地成交记录（≥5条），起始价/成交价/溢价率解析正确
2. 上海土地市场（Playwright 过瑞数）交易结果 + 详情起始价可解析
3. premium_rate = (deal_price-start_price)/start_price*100 复算一致

用法：
    python crawler/test_land.py              # 北京（快，requests）
    python crawler/test_land.py --sh         # 加测上海（需 playwright）
    uv run --with playwright python crawler/test_land.py --sh
"""

from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import land_auction as la  # noqa: E402

FAIL = 0


def check(name: str, cond: bool, extra: str = "") -> None:
    global FAIL
    mark = "PASS" if cond else "FAIL"
    if not cond:
        FAIL += 1
    print(f"  [{mark}] {name}{(' | ' + extra) if extra else ''}")


def show(r: dict) -> str:
    return (f"{r['deal_date']} | {r['district']} | {r['location'][:26]} | "
            f"起始 {r['start_price']} 万 | 成交 {r['deal_price']} 万 | "
            f"溢价 {r['premium_rate']}% | 楼面 {r['floor_price']} 元/㎡ | {r['usage']}")


def test_bj() -> None:
    print("== 北京：规自委土地成交一览（真实接口） ==")
    rows = la.crawl_bj(max_pages=1, limit=50)
    check("返回 ≥5 条", len(rows) >= 5, f"实际 {len(rows)} 条")

    with_price = [r for r in rows if r["start_price"] and r["deal_price"] is not None]
    check("起始价+成交价 ≥5 条", len(with_price) >= 5, f"实际 {len(with_price)} 条")

    with_prem = [r for r in rows if r["premium_rate"] is not None]
    check("溢价率可算 ≥5 条", len(with_prem) >= 5, f"实际 {len(with_prem)} 条")

    ok = all(
        abs(r["premium_rate"] - round((r["deal_price"] - r["start_price"]) / r["start_price"] * 100, 4)) < 1e-6
        for r in with_prem
    )
    check("premium_rate 公式复算一致", ok)

    check("字段齐备（区/日期/竞得人/用途）",
          all(r["deal_date"] and r["buyer"] and r["usage"] for r in with_price[:5]),
          "district 允许为 None（未识别区划代码时）")

    check("land_id 唯一", len({r["land_id"] for r in rows}) == len(rows))

    print("\n  样本（前 6 条）:")
    for r in rows[:6]:
        print("   ", show(r))

    # 住宅溢价示例
    res = [r for r in rows if r["usage"] and ("住宅" in r["usage"] or "居住" in r["usage"])]
    if res:
        print("\n  住宅类样本:")
        for r in res[:3]:
            print("   ", show(r))


def test_sh() -> None:
    print("\n== 上海：土地市场交易结果（真实抓取，Playwright 过瑞数） ==")
    rows = la.crawl_sh(max_pages=1, limit=10, with_detail=True)
    check("返回 ≥5 条", len(rows) >= 5, f"实际 {len(rows)} 条")

    with_price = [r for r in rows if r["start_price"] and r["deal_price"] is not None]
    check("起始价+成交价 ≥3 条（详情接口）", len(with_price) >= 3, f"实际 {len(with_price)} 条")

    with_prem = [r for r in rows if r["premium_rate"] is not None]
    ok = all(
        abs(r["premium_rate"] - round((r["deal_price"] - r["start_price"]) / r["start_price"] * 100, 4)) < 1e-6
        for r in with_prem
    )
    check("premium_rate 公式复算一致", ok and bool(with_prem), f"可算 {len(with_prem)} 条")

    check("用途/区域解析", sum(1 for r in rows if r["usage"] and r["district"]) >= 3)

    print("\n  样本:")
    for r in rows[:6]:
        print("   ", show(r))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sh", action="store_true", help="加测上海（需 playwright）")
    args = ap.parse_args()

    test_bj()
    if args.sh:
        test_sh()

    print(f"\n{'全部通过' if FAIL == 0 else f'失败 {FAIL} 项'}")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
