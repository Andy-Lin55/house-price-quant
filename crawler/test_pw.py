#!/usr/bin/env python3
"""Playwright 爬虫验证脚本：真实抓取北京挂牌列表，验证字段与风控行为。

【2026-10-10 实测基线】
- pg1：Playwright 渲染可正常抓取（~28条），字段完整，followInfo 解析达标。
- pg2+：链家网关级风控（WAF，基于 IP/会话信誉）在 HTTP 层直接 302 到
  hip.lianjia.com/captcha，Playwright/headless/stealth/会话预热均无法绕过。
  详见 docs/CRAWLER_NOTES.md。

因此本脚本的断言分两层：
  A. pg1 必须成功（字段完整 + followInfo ≥90%）——这是爬虫的可用基线；
  B. pg2 的行为被**如实记录**（成功或 captcha），不强行判失败，
     作为风控状态的回归探针：若某天 pg2 能过，说明风控策略变了，可启用全量。

运行：
    uv run --with playwright python crawler/test_pw.py

前置：首次需 `uv run --with playwright playwright install chromium`
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from lianjia_pw import fetch_page_html, is_captcha_url  # noqa: E402
from lianjia_snapshot import (  # noqa: E402
    CITY_HOSTS,
    CaptchaBlockedError,
    parse_listing_page,
    parse_total_pages,
)
from playwright_stealth import (  # noqa: E402
    apply_stealth,
    build_context_kwargs,
    build_launch_kwargs,
)

CITY = "bj"
MIN_RECORDS = 20                  # pg1 至少应有 20 条（实测约 28-30）
FOLLOW_PARSE_MIN_RATE = 0.90


async def run() -> int:
    from playwright.async_api import async_playwright

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(**build_launch_kwargs(headless=True))
        context = await browser.new_context(**build_context_kwargs())
        await apply_stealth(context)
        page = await context.new_page()

        try:
            # ---- A. pg1 必须成功 ----
            url1 = f"{CITY_HOSTS[CITY]}pg1/"
            print(f"[test] A. fetch pg1: {url1}")
            html = await fetch_page_html(page, url1)
            if is_captcha_url(page.url):
                print(f"[test] FAIL: pg1 redirected to captcha -> {page.url}")
                return 1

            total = parse_total_pages(html)
            print(f"[test] totalPage={total}")
            records = parse_listing_page(html, CITY)
            n = len(records)
            print(f"[test] pg1 parsed {n} records")
            if n < MIN_RECORDS:
                print(f"[test] FAIL: pg1 too few records ({n} < {MIN_RECORDS})")
                return 1

            # 字段完整性
            missing = [r.hhid for r in records
                       if not (r.hhid and r.title and r.link and r.total_price and r.unit_price)]
            if missing:
                print(f"[test] FAIL: required fields missing for {len(missing)} records, e.g. {missing[:5]}")
                return 1

            # followInfo 解析率
            follow_ok = sum(r.follow_count is not None and r.days_on_market is not None
                            for r in records)
            rate = follow_ok / n
            print(f"[test] pg1 followInfo parse rate: {follow_ok}/{n} = {rate:.1%}")
            if rate < FOLLOW_PARSE_MIN_RATE:
                print(f"[test] FAIL: followInfo rate {rate:.1%} < 90%")
                return 1

            # days_on_market 合理性
            for r in records:
                if r.days_on_market is not None and not (0 <= r.days_on_market <= 3650):
                    print(f"[test] FAIL: days_on_market out of range: {r.hhid} {r.days_on_market}")
                    return 1

            # ---- B. pg2 风控探针（如实记录，不判失败） ----
            print("\n[test] B. probe pg2 (风控回归探针，结果仅记录不判失败)")
            await asyncio.sleep(2.0)
            pg2_status = "unknown"
            try:
                url2 = f"{CITY_HOSTS[CITY]}pg2/"
                html2 = await fetch_page_html(page, url2)
                if is_captcha_url(page.url):
                    pg2_status = "captcha"
                else:
                    recs2 = parse_listing_page(html2, CITY)
                    pg2_status = f"success({len(recs2)} records)"
            except CaptchaBlockedError:
                pg2_status = "captcha"
            except Exception as e:  # noqa: BLE001
                pg2_status = f"error({e})"

            print(f"[test] pg2 status: {pg2_status}")
            if pg2_status == "captcha":
                print("[test] pg2 仍被网关风控拦截（符合 2026-10-10 基线预期）")
            elif pg2_status.startswith("success"):
                print("[test] *** pg2 抓取成功！风控策略可能已松动，可评估启用全量抓取 ***")

            # 样本
            print("\n===== pg1 样本（前2条） =====")
            for r in records[:2]:
                print(f"  hhid={r.hhid} | {r.title[:30]}")
                print(f"    {r.community}/{r.bizcircle}/{r.district} | "
                      f"{r.total_price}万 {r.unit_price}元/平 | {r.layout} {r.area}平")
                print(f"    follow: '{r.follow_text}' -> count={r.follow_count}, dom={r.days_on_market}")

            print("\n[test] RESULT: pg1 基线 PASSED ✅（pg2 探针结果已如实记录）")
            return 0
        finally:
            await context.close()
            await browser.close()


if __name__ == "__main__":
    sys.exit(asyncio.run(run()))
