#!/usr/bin/env python3
"""
宏观因子采集脚本 (任务C + 任务2 升级)
====================================
采集 fact_macro_panel 所需的宏观因子:

  --- v1 (任务C, 保留) ---
  P0  nbs_price_index_mom / nbs_price_index_yoy
        统计局70城新房价格指数 (北京/上海)
        来源: GitHub 851235550/how-to-buy-house 仓库月度CSV镜像
  P0  lpr_5y
        5年期以上LPR (2019-08起, 此前留空 —— LPR机制2019年8月才改革)
        来源: akshare macro_china_lpr (中国外汇交易中心/央行)
  P0  m2_yoy
        M2 货币供应同比
        来源: akshare macro_china_m2_yearly (月度频率, 央行公布)
  P1  first_mortgage_rate
        首套房贷利率 (全国平均水平) —— LPR5Y + 公开政策加点规则估算
  P1  credit_impulse
        近12个月社融增量合计 / 近4个季度名义GDP合计 * 100

  --- v2 (任务2, 新增; 来源均为 akshare) ---
  P0  nbs_secondhand_index_mom / _yoy / _fixed
        统计局70城**二手住宅**价格指数 (环比/同比/定基), 城市口径 bj/sh
        来源: akshare macro_china_new_house_price
        ⚠️ 定基列 2020-12 后源数据停更 (NaN)
  P1  real_estate_climate_idx
        国房景气指数最新值 (全国口径, 对 bj/sh 行填相同值)
        来源: akshare macro_china_real_estate
  P1  m1_yoy / m1_m2_scissors
        M1 同比; 剪刀差 = m1_yoy - m2_yoy (全国口径)
        来源: akshare macro_china_money_supply
  P1  fai_yoy
        固定资产投资当月同比 (全国口径)
        来源: akshare macro_china_gdzctz
  P2  land_premium_rate / population_inflow / policy_event
        留空 (TODO), Schema 已预留

运行方式:
  uv run --with akshare python crawler/macro_sync.py

产物:
  data/macro/macro_factors.csv   长表 (month, city, 各因子), 供 load_macro.py 入库
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "data" / "macro"
RAW_DIR = OUT_DIR / "raw_70city"
OUT_CSV = OUT_DIR / "macro_factors.csv"

CITY_MAP = {"北京": "bj", "上海": "sh"}

# 观察到的两类 CSV 表头 (列序一致, 文字不同):
#   城市,环比(上月=100),同比(上年同月=100),定基(2020年=100),2022年6月实际房价(假设5月为100)
#   城市,2025-02环比,2025-02同比,2025-02 1-2月平均,2025-02实际房价
NBS_COLS = ["city_name", "mom", "yoy", "fixed_base", "actual_price"]


# ---------------------------------------------------------------------------
# 1. 统计局70城指数 (GitHub 镜像)
# ---------------------------------------------------------------------------
def gh_get_text(url: str) -> str:
    """通过 gh cli 拉取 GitHub raw 文件内容 (复用本机 gh 鉴权)。"""
    res = subprocess.run(
        ["gh", "api", url, "-H", "Accept: application/vnd.github.raw"],
        capture_output=True, text=True, check=True,
    )
    return res.stdout


def sync_nbs_70city() -> pd.DataFrame:
    """下载并解析全部 70 城月度 CSV, 提取北京/上海行。"""
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    # 目录 listing
    res = subprocess.run(
        ["gh", "api",
         "repos/851235550/how-to-buy-house/contents/src/Pages/Home/data",
         "--jq", ".[].name"],
        capture_output=True, text=True, check=True,
    )
    files = sorted(f for f in res.stdout.split() if f.endswith(".csv"))
    print(f"[nbs] 远端共 {len(files)} 个月度文件 ({files[0]} ~ {files[-1]})")

    rows = []
    for fname in files:
        month = f"{fname[:4]}-{fname[4:6]}-01"
        local = RAW_DIR / fname
        if not local.exists():
            text = gh_get_text(
                f"repos/851235550/how-to-buy-house/contents/src/Pages/Home/data/{fname}"
            )
            local.write_text(text, encoding="utf-8")
            time.sleep(0.2)  # 轻微限速, 避免触发 GitHub 限流
        df = pd.read_csv(local, header=None, names=NBS_COLS, skiprows=1)
        for cn, code in CITY_MAP.items():
            hit = df[df["city_name"] == cn]
            if hit.empty:
                print(f"[nbs][warn] {fname} 未找到 {cn} 行")
                continue
            r = hit.iloc[0]
            rows.append({
                "month": month, "city": code,
                "nbs_price_index_mom": float(r["mom"]),
                "nbs_price_index_yoy": float(r["yoy"]),
            })
    out = pd.DataFrame(rows)
    print(f"[nbs] 解析完成: {len(out)} 行, "
          f"{out['month'].min()[:7]} ~ {out['month'].max()[:7]}, "
          f"城市 {sorted(out['city'].unique())}")
    return out


# ---------------------------------------------------------------------------
# 2. LPR (akshare)
# ---------------------------------------------------------------------------
def sync_lpr() -> pd.DataFrame:
    """5年期以上 LPR, 月度频率 (每月20日左右公布, 取当月值)。"""
    import akshare as ak

    df = ak.macro_china_lpr()
    df["TRADE_DATE"] = pd.to_datetime(df["TRADE_DATE"])
    df = df.dropna(subset=["LPR5Y"]).copy()
    df["month"] = df["TRADE_DATE"].values.astype("datetime64[M]")
    # 同月多次报价取最后一次 (实际每月一次)
    out = df.groupby("month", as_index=False)["LPR5Y"].last()
    out.columns = ["month", "lpr_5y"]
    out["month"] = out["month"].dt.strftime("%Y-%m-%d")
    print(f"[lpr] {len(out)} 个月, {out['month'].min()[:7]} ~ {out['month'].max()[:7]}")
    return out


# ---------------------------------------------------------------------------
# 3. M2 同比 (akshare)
# ---------------------------------------------------------------------------
def sync_m2() -> pd.DataFrame:
    """M2 货币供应同比 (今值列为实际公布值; 报告日期即数据所属月份)。"""
    import akshare as ak

    df = ak.macro_china_m2_yearly()
    df["日期"] = pd.to_datetime(df["日期"])
    df = df.dropna(subset=["今值"]).copy()
    df["month"] = df["日期"].values.astype("datetime64[M]")
    out = df.groupby("month", as_index=False)["今值"].last()
    out.columns = ["month", "m2_yoy"]
    out["month"] = out["month"].dt.strftime("%Y-%m-%d")
    print(f"[m2] {len(out)} 个月, {out['month'].min()[:7]} ~ {out['month'].max()[:7]}")
    return out


# ---------------------------------------------------------------------------
# 4. 首套房贷利率 (LPR5Y + 政策加点估算)
# ---------------------------------------------------------------------------
# 全国首套房贷利率政策下限的公开关键时点 (来源见 MACRO_DATA_REPORT.md):
#   (起始月, 相对LPR5Y的加点bp)  —— bp 可为负 (减点)
MORTGAGE_RULES = [
    ("2019-08", None),   # LPR 改革前无数据; 2019-08 起首套不得低于 LPR
    ("2019-10", 0),      # 2019-10-08 起: 首套 ≥ LPR (加点≥0), 取下限 0bp
    ("2022-05", -20),    # 央行/银保监 2022-05-15: 首套下限降为 LPR-20bp
    ("2022-09", -60),    # 2022-09-29 阶段性放宽, 部分城市自主下调(取主流-60bp)
    ("2023-01", -50),    # 2023-01 动态调整机制, 多数城市 -50bp 左右
    ("2024-05", -30),    # 2024-05-17 取消全国下限, 主要城市约 LPR-30~45bp
    ("2024-07", -45),    # 2024-07 后一线主流 LPR-45bp (京沪首套3.05%@3.5)
]
MORTGAGE_BP_MAP = {k: v for k, v in MORTGAGE_RULES}


def build_first_mortgage_rate(lpr: pd.DataFrame) -> pd.DataFrame:
    """用 LPR5Y 月度序列 + 政策加点规则生成估算的首套房贷利率月度序列。"""
    df = lpr.copy()
    df["bp"] = df["month"].str[:7].map(
        lambda ym: next(
            (bp for start, bp in reversed(MORTGAGE_RULES) if ym >= start), None
        )
    )
    df["first_mortgage_rate"] = df["lpr_5y"] + df["bp"].fillna(0) / 100.0
    out = df[["month", "first_mortgage_rate"]]
    print(f"[mortgage] 估算序列 {len(out)} 个月 (规则加点, 见报告)")
    return out


# ---------------------------------------------------------------------------
# 5. credit_impulse (社融TTM / GDP TTM)
# ---------------------------------------------------------------------------
def sync_credit_impulse() -> pd.DataFrame:
    """近12个月社融增量合计 / 近4个季度名义GDP合计 * 100 (%)。"""
    import akshare as ak

    sf = ak.macro_china_shrzgm()  # 亿元, 月度增量, 201501 起
    sf["month"] = pd.to_datetime(sf["月份"], format="%Y%m")
    sf = sf[["month", "社会融资规模增量"]].rename(
        columns={"社会融资规模增量": "sf_inc"})
    sf = sf.set_index("month").sort_index()
    sf_ttm = sf["sf_inc"].rolling(12, min_periods=12).sum()

    gdp = ak.macro_china_gdp()  # 亿元, 季度累计值 (如 "2025年第1-2季度")
    gdp = gdp[["季度", "国内生产总值-绝对值"]].rename(
        columns={"国内生产总值-绝对值": "gdp_cum"})
    # 季度字符串形如 "2025年第1-2季度" 或 "2025年第1季度"
    def parse_quarter(s: str) -> pd.Timestamp:
        year = int(s[:4])
        part = s.split("第")[1]              # "1-2季度" / "1季度"
        end_q = int(part.replace("季度", "").split("-")[-1])
        return pd.Timestamp(year=year, month=end_q * 3, day=1)
    gdp["qdate"] = gdp["季度"].map(parse_quarter)
    gdp = gdp.set_index("qdate").sort_index()
    # 累计 → 单季
    gdp["gdp_q"] = gdp["gdp_cum"].diff()
    gdp.loc[gdp.index.month == 3, "gdp_q"] = gdp["gdp_cum"]  # Q1 单季=累计
    gdp_ttm = gdp["gdp_q"].rolling(4, min_periods=4).sum()

    # 对齐到月: 每个社融月份使用"已公布的最近一个季度"的 GDP TTM
    # 季度 GDP 约在季后 15-20 天公布, 保守取季末后延 1 个月可见
    rows = []
    for m, sf_val in sf_ttm.items():
        if pd.isna(sf_val):
            continue
        visible = gdp_ttm[gdp_ttm.index <= m - pd.offsets.MonthBegin(1)]
        if visible.empty:
            continue
        g = visible.iloc[-1]
        rows.append({"month": m.strftime("%Y-%m-%d"),
                     "credit_impulse": round(float(sf_val / g * 100), 2)})
    out = pd.DataFrame(rows)
    print(f"[credit] {len(out)} 个月, {out['month'].min()[:7]} ~ {out['month'].max()[:7]}")
    return out


# ---------------------------------------------------------------------------
# 6. 统计局70城二手住宅价格指数 (akshare, 任务2 新增)
# ---------------------------------------------------------------------------
def sync_nbs_secondhand() -> pd.DataFrame:
    """70城二手住宅价格指数 (环比/同比/定基), 提取北京/上海行。

    接口 macro_china_new_house_price 同时含新房/二手房, 此处只取二手房三列,
    避免与 v1 GitHub 镜像的新房口径混淆 (新旧并存, 入库不覆盖)。
    ⚠️ 定基列 2020-12 后源数据停更为 NaN, 属源数据现状, 非采集缺陷。
    """
    import akshare as ak

    df = ak.macro_china_new_house_price()
    df = df[df["城市"].isin(CITY_MAP.keys())].copy()
    df["month"] = pd.to_datetime(df["日期"]).dt.strftime("%Y-%m-%d")
    df["city"] = df["城市"].map(CITY_MAP)
    out = df[["month", "city",
              "二手住宅价格指数-环比", "二手住宅价格指数-同比", "二手住宅价格指数-定基"]]
    out.columns = ["month", "city",
                   "nbs_secondhand_index_mom",
                   "nbs_secondhand_index_yoy",
                   "nbs_secondhand_index_fixed"]
    out = out.sort_values(["month", "city"]).reset_index(drop=True)
    mom_na = int(out["nbs_secondhand_index_mom"].isna().sum())
    fixed_na = int(out["nbs_secondhand_index_fixed"].isna().sum())
    print(f"[secondhand] {len(out)} 行, "
          f"{out['month'].min()[:7]} ~ {out['month'].max()[:7]}, "
          f"mom 缺失 {mom_na} 行, 定基缺失 {fixed_na} 行 (2021起源数据停更)")
    return out


# ---------------------------------------------------------------------------
# 7. 国房景气指数 (akshare, 任务2 新增, 全国口径)
# ---------------------------------------------------------------------------
def sync_real_estate_climate() -> pd.DataFrame:
    """国房景气指数最新值, 月度频率, 全国口径 (无城市维度)。"""
    import akshare as ak

    df = ak.macro_china_real_estate()
    df["month"] = pd.to_datetime(df["日期"]).dt.strftime("%Y-%m-%d")
    out = df[["month", "最新值"]].rename(columns={"最新值": "real_estate_climate_idx"})
    out = out.dropna(subset=["real_estate_climate_idx"]).reset_index(drop=True)
    print(f"[climate] {len(out)} 个月, "
          f"{out['month'].min()[:7]} ~ {out['month'].max()[:7]}")
    return out


# ---------------------------------------------------------------------------
# 8. M1 同比 + M1-M2 剪刀差 (akshare, 任务2 新增, 全国口径)
# ---------------------------------------------------------------------------
def sync_money_supply() -> pd.DataFrame:
    """M1/M2 同比 (macro_china_money_supply), 并计算剪刀差 = m1_yoy - m2_yoy。

    ⚠️ 口径修正 (2026-10-10 验收时发现):
    v1 的 m2_yoy 来自 macro_china_m2_yearly, 其"日期"是**报告发布日**
    (如 2024-01-12 发布的是 2023-12 数据), v1 误当数据月, 整体后错 1 个月。
    本接口"月份"为数据所属月, 是权威口径。因此:
      - m2_yoy_fixed: 用本接口 M2 同比生成, 供 load_macro 修正面板 m2_yoy
      - m1_m2_scissors: 同接口同月 m1_yoy - m2_yoy, 保证严格一致
    """
    import akshare as ak
    import re

    df = ak.macro_china_money_supply()

    def parse_ym(s: str) -> str:
        m = re.match(r"(\d{4})年(\d{2})月份", str(s).strip())
        if not m:
            return None
        return f"{m.group(1)}-{m.group(2)}-01"

    df["month"] = df["月份"].map(parse_ym)
    df = df.dropna(subset=["month"]).copy()
    df["m1_yoy"] = pd.to_numeric(df["货币(M1)-同比增长"], errors="coerce")
    df["m2_yoy_fixed"] = pd.to_numeric(df["货币和准货币(M2)-同比增长"], errors="coerce")
    df["m1_m2_scissors"] = (df["m1_yoy"] - df["m2_yoy_fixed"]).round(2)
    out = (df[["month", "m1_yoy", "m2_yoy_fixed", "m1_m2_scissors"]]
           .dropna(subset=["m1_yoy"]).sort_values("month").reset_index(drop=True))
    print(f"[m1] {len(out)} 个月, "
          f"{out['month'].min()[:7]} ~ {out['month'].max()[:7]} "
          f"(含 m2_yoy_fixed 修正序列)")
    return out


# ---------------------------------------------------------------------------
# 9. 固定资产投资当月同比 (akshare, 任务2 新增, 全国口径)
# ---------------------------------------------------------------------------
def sync_fai() -> pd.DataFrame:
    """固定资产投资当月同比 (macro_china_gdzctz), 全国口径。

    注: 每年 1 月无单月值 (统计局 1-2 月合并发布, 计入 2 月),
    故 1 月 fai_yoy 为空属正常。
    """
    import akshare as ak
    import re

    df = ak.macro_china_gdzctz()

    def parse_ym(s: str) -> str:
        m = re.match(r"(\d{4})年(\d{2})月份", str(s).strip())
        if not m:
            return None
        return f"{m.group(1)}-{m.group(2)}-01"

    df["month"] = df["月份"].map(parse_ym)
    df = df.dropna(subset=["month"]).copy()
    df["fai_yoy"] = pd.to_numeric(df["同比增长"], errors="coerce")
    out = df[["month", "fai_yoy"]].sort_values("month").reset_index(drop=True)
    na = int(out["fai_yoy"].isna().sum())
    print(f"[fai] {len(out)} 个月, "
          f"{out['month'].min()[:7]} ~ {out['month'].max()[:7]}, "
          f"同比缺失 {na} 个月 (主要为各年1月)")
    return out


# ---------------------------------------------------------------------------
# main: 合并为长表
# ---------------------------------------------------------------------------
def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    nbs = sync_nbs_70city()                 # month, city, mom, yoy  (新房, v1)
    lpr = sync_lpr()                        # month, lpr_5y
    m2 = sync_m2()                          # month, m2_yoy
    mort = build_first_mortgage_rate(lpr)   # month, first_mortgage_rate
    credit = sync_credit_impulse()          # month, credit_impulse
    # --- 任务2 新增 ---
    sh2 = sync_nbs_secondhand()             # month, city, 二手房 mom/yoy/fixed
    climate = sync_real_estate_climate()    # month, real_estate_climate_idx (全国)
    m1 = sync_money_supply()                # month, m1_yoy, m1_m2_scissors (全国)
    fai = sync_fai()                        # month, fai_yoy (全国)

    # 月份 × 城市 全组合 (全国口径因子对两城市填相同值, 70城指数各城市不同)
    months = pd.DataFrame({"month": sorted(set(
        list(nbs["month"]) + list(lpr["month"]) + list(m2["month"])
        + list(credit["month"]) + list(sh2["month"]) + list(climate["month"])
        + list(m1["month"]) + list(fai["month"])
    ))})
    panel = months.merge(
        pd.DataFrame({"city": ["bj", "sh"]}), how="cross"
    )
    panel = (panel
             .merge(nbs, on=["month", "city"], how="left")
             .merge(lpr, on="month", how="left")
             .merge(mort, on="month", how="left")
             .merge(m2, on="month", how="left")
             .merge(credit, on="month", how="left")
             .merge(sh2, on=["month", "city"], how="left")
             .merge(climate, on="month", how="left")
             .merge(m1, on="month", how="left")
             .merge(fai, on="month", how="left")
             .sort_values(["month", "city"])
             .reset_index(drop=True))

    # m2_yoy 口径修正: money_supply 接口的 M2 同比是数据所属月 (权威),
    # 优先于 v1 错位序列; 仅当修正序列缺失时 (如 2025-09 后) 回退 v1 值。
    if "m2_yoy_fixed" in panel.columns:
        panel["m2_yoy"] = panel["m2_yoy_fixed"].combine_first(panel["m2_yoy"])
        panel = panel.drop(columns=["m2_yoy_fixed"])

    # P2 占位列
    panel["land_premium_rate"] = None
    panel["population_inflow"] = None
    panel["policy_event"] = None

    panel.to_csv(OUT_CSV, index=False, encoding="utf-8-sig")
    cov = {c: int(panel[c].notna().sum()) for c in panel.columns
           if c not in ("month", "city")}
    print(f"\n[done] {OUT_CSV}  rows={len(panel)}  "
          f"months={panel['month'].min()[:7]}~{panel['month'].max()[:7]}")
    print("[coverage] 非空行数:", json.dumps(cov, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    sys.exit(main())
