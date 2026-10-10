#!/usr/bin/env python3
"""
地产股数据采集脚本 (任务: tushare 地产股因子)
================================================
采集地产开发商股价/估值/基本面数据，写入 db/house.db。
为"地产股领先房价"因子研究提供数据底座。

数据范围:
  - fetch_estate_index      801181.SI 房地产开发 + 801183.SI 房地产服务
                            行业指数日行情 (2015-01-01 至今)
  - fetch_developer_list    房地产开发 102 家成分股 → dim_developer
  - fetch_developer_daily   头部 30 家开发商 (按 total_mv 排序)
                            daily + daily_basic 合并 (2015 至今, 分批拉取)
  - fetch_developer_fina    头部 30 家 fina_indicator (近 5 年季报)

幂等设计: INSERT OR REPLACE, 可安全重跑。
限流:     每次请求后 sleep 0.3s (每分钟 ≤ 200 次), 大批量分年拉取。

运行方式:
  uv run --with tushare python crawler/tushare_estate_sync.py
  uv run --with tushare python crawler/tushare_estate_sync.py --only index
  uv run --with tushare python crawler/tushare_estate_sync.py --only list
  uv run --with tushare python crawler/tushare_estate_sync.py --only daily
  uv run --with tushare python crawler/tushare_estate_sync.py --only fina
  uv run --with tushare python crawler/tushare_estate_sync.py --top-n 30
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
import time
from pathlib import Path

import pandas as pd
import tushare as ts

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "db" / "house.db"
INIT_SQL = ROOT / "db" / "estate_init.sql"
PREVIEW_DIR = ROOT / "data" / "macro"
PREVIEW_CSV = PREVIEW_DIR / "estate_index_preview.csv"

# 行业指数: 房地产开发 + 房地产服务
ESTATE_INDEX_CODES = ["801181.SI", "801183.SI"]
START_DATE = "20150101"          # 个股/指数起始日期
FINA_START_DATE = "20200101"     # 财务指标近 5 年
TOP_N_DEFAULT = 30               # 头部开发商数量
SLEEP_SEC = 0.3                  # 限流: 每次请求间隔 (每分钟 ≤ 200 次)

# 分年拉取窗口 (避免单次请求数据量过大触发限流/超时)
YEAR_WINDOWS = [
    ("20150101", "20161231"),
    ("20170101", "20181231"),
    ("20190101", "20201231"),
    ("20210101", "20221231"),
    ("20230101", "20241231"),
    ("20250101", "20991231"),   # 至今
]


# ---------------------------------------------------------------------------
# 基础设施
# ---------------------------------------------------------------------------
def get_pro():
    """获取 tushare pro API 实例 (token 由 MCP/环境内置)。"""
    return ts.pro_api()


def init_db(conn: sqlite3.Connection) -> None:
    """执行 estate_init.sql 建表 (幂等)。"""
    sql = INIT_SQL.read_text(encoding="utf-8")
    conn.executescript(sql)
    conn.commit()
    print(f"[init] 建表完成: {INIT_SQL.name}")


def sleep_throttle() -> None:
    time.sleep(SLEEP_SEC)


def upsert_df(conn: sqlite3.Connection, df: pd.DataFrame, table: str) -> int:
    """INSERT OR REPLACE 方式写入 DataFrame, 返回写入行数。"""
    if df is None or df.empty:
        return 0
    cols = list(df.columns)
    placeholders = ",".join(["?"] * len(cols))
    col_sql = ",".join(cols)
    sql = f"INSERT OR REPLACE INTO {table} ({col_sql}) VALUES ({placeholders})"
    rows = [tuple(None if pd.isna(v) else v for v in row) for row in df.itertuples(index=False)]
    conn.executemany(sql, rows)
    conn.commit()
    return len(rows)


# ---------------------------------------------------------------------------
# 1. 行业指数日行情
# ---------------------------------------------------------------------------
def fetch_estate_index(conn: sqlite3.Connection, pro) -> dict:
    """采集房地产开发/房地产服务行业指数日行情 (2015 至今)。"""
    print("\n=== [1/4] 行业指数日行情 ===")
    stats = {}
    for code in ESTATE_INDEX_CODES:
        frames = []
        for s, e in YEAR_WINDOWS:
            df = pro.sw_daily(ts_code=code, start_date=s, end_date=e)
            sleep_throttle()
            if df is not None and not df.empty:
                frames.append(df)
        if not frames:
            print(f"  [warn] {code} 无数据")
            stats[code] = 0
            continue
        full = pd.concat(frames, ignore_index=True).drop_duplicates(
            subset=["trade_date", "ts_code"], keep="last"
        )
        # trade_date: 20241010 -> 2024-10-10
        full["trade_date"] = pd.to_datetime(full["trade_date"]).dt.strftime("%Y-%m-%d")
        out = full[["trade_date", "ts_code", "close", "pe", "pb",
                    "total_mv", "pct_change", "vol", "amount"]]
        n = upsert_df(conn, out, "fact_estate_index_daily")
        stats[code] = n
        print(f"  {code} ({full['name'].iloc[0] if 'name' in full else code}): {n} 行 "
              f"[{out['trade_date'].min()} ~ {out['trade_date'].max()}]")
    return stats


def export_index_preview(conn: sqlite3.Connection) -> None:
    """导出行业指数近期数据预览 CSV。"""
    PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
    df = pd.read_sql_query(
        """
        SELECT trade_date, ts_code, close, pe, pb, total_mv, pct_change, vol, amount
        FROM fact_estate_index_daily
        WHERE trade_date >= date('now', '-24 months')
        ORDER BY ts_code, trade_date DESC
        """,
        conn,
    )
    df.to_csv(PREVIEW_CSV, index=False, encoding="utf-8-sig")
    print(f"  [preview] 导出 {len(df)} 行 → {PREVIEW_CSV.relative_to(ROOT)}")


# ---------------------------------------------------------------------------
# 2. 开发商成分股维度表
# ---------------------------------------------------------------------------
def fetch_developer_list(conn: sqlite3.Connection, pro) -> pd.DataFrame:
    """采集房地产开发 102 家成分股 → dim_developer。"""
    print("\n=== [2/4] 开发商成分股 ===")
    df = pro.index_member_all(l2_code="801181.SI", is_new="Y")
    sleep_throttle()
    if df is None or df.empty:
        print("  [error] 成分股为空")
        return pd.DataFrame()
    out = df[["ts_code", "name", "l2_name", "in_date", "is_new"]].copy()
    n = upsert_df(conn, out, "dim_developer")
    print(f"  dim_developer: {n} 家 (万科A=000002.SZ 等)")
    return out


def pick_top_developers(conn: sqlite3.Connection, pro, top_n: int) -> list[str]:
    """按最新 total_mv 排序选取头部 top_n 家开发商。

    策略: daily_basic 不支持逗号分隔多 ts_code (实测返回空),
    但支持单日全市场查询 (~5400 行), 一次请求即可拿到全部成分股市值。
    向前回溯最多 10 个交易日以应对节假日。
    """
    dim = pd.read_sql_query("SELECT ts_code, name FROM dim_developer", conn)
    if dim.empty:
        return []
    codes = set(dim["ts_code"].tolist())
    name_map = dict(zip(dim["ts_code"], dim["name"]))

    # 向前回溯找最近一个有数据的交易日
    today = pd.Timestamp.now()
    mv = pd.DataFrame()
    for delta in range(0, 15):
        d = (today - pd.Timedelta(days=delta)).strftime("%Y%m%d")
        try:
            df = pro.daily_basic(trade_date=d, fields="ts_code,trade_date,total_mv")
            sleep_throttle()
            if df is not None and not df.empty:
                mv = df[df["ts_code"].isin(codes)]
                if not mv.empty:
                    print(f"  市值基准日: {d} (命中 {len(mv)}/{len(codes)} 家成分股)")
                    break
        except Exception as e:
            print(f"  [warn] daily_basic {d} 失败: {e}")
            sleep_throttle()
    if mv.empty:
        # 降级: 无法获取市值则按代码排序取前 top_n
        print("  [warn] 无法获取市值, 按 ts_code 排序降级选取")
        return sorted(codes)[:top_n]
    mv = mv.sort_values("total_mv", ascending=False)
    top_codes = mv["ts_code"].head(top_n).tolist()
    print(f"  头部 {len(top_codes)} 家开发商 (按 total_mv):")
    for c in top_codes:
        m = mv[mv["ts_code"] == c]["total_mv"].iloc[0]
        print(f"    {c}  {name_map.get(c, '?'):<10}  总市值 {m/10000:.0f} 亿")
    return top_codes


# ---------------------------------------------------------------------------
# 3. 开发商个股日线 + 估值
# ---------------------------------------------------------------------------
def fetch_developer_daily(conn: sqlite3.Connection, pro, top_codes: list[str]) -> int:
    """采集头部开发商 daily + daily_basic 合并 (2015 至今, 分年拉取)。"""
    print("\n=== [3/4] 开发商个股日线 + 估值 ===")
    total_rows = 0
    for idx, code in enumerate(top_codes, 1):
        frames = []
        for s, e in YEAR_WINDOWS:
            try:
                # daily 行情
                d = pro.daily(ts_code=code, start_date=s, end_date=e,
                              fields="ts_code,trade_date,close,pct_chg")
                sleep_throttle()
                # daily_basic 估值
                b = pro.daily_basic(ts_code=code, start_date=s, end_date=e,
                                    fields="ts_code,trade_date,pe,pb,ps,turnover_rate,total_mv")
                sleep_throttle()
                if d is not None and not d.empty and b is not None and not b.empty:
                    merged = pd.merge(d, b, on=["ts_code", "trade_date"], how="outer")
                    frames.append(merged)
                elif d is not None and not d.empty:
                    frames.append(d)
            except Exception as e:
                print(f"    [warn] {code} {s}-{e}: {e}")
                sleep_throttle()
        if not frames:
            print(f"  [{idx}/{len(top_codes)}] {code} 无数据")
            continue
        full = pd.concat(frames, ignore_index=True).drop_duplicates(
            subset=["trade_date", "ts_code"], keep="last"
        )
        full["trade_date"] = pd.to_datetime(full["trade_date"]).dt.strftime("%Y-%m-%d")
        for col in ["pe", "pb", "ps", "turnover_rate", "total_mv"]:
            if col not in full.columns:
                full[col] = None
        out = full[["trade_date", "ts_code", "close", "pct_chg",
                    "pe", "pb", "ps", "turnover_rate", "total_mv"]]
        n = upsert_df(conn, out, "fact_developer_daily")
        total_rows += n
        print(f"  [{idx}/{len(top_codes)}] {code}: {n} 行 "
              f"[{out['trade_date'].min()} ~ {out['trade_date'].max()}]")
    return total_rows


# ---------------------------------------------------------------------------
# 4. 开发商财务指标 (近 5 年季报)
# ---------------------------------------------------------------------------
def fetch_developer_fina(conn: sqlite3.Connection, pro, top_codes: list[str]) -> int:
    """采集头部开发商 fina_indicator (近 5 年季报)。"""
    print("\n=== [4/4] 开发商财务指标 ===")
    total_rows = 0
    for idx, code in enumerate(top_codes, 1):
        try:
            df = pro.fina_indicator(ts_code=code, start_date=FINA_START_DATE,
                                    fields="ts_code,end_date,ann_date,roe,grossprofit_margin,"
                                           "debt_to_assets,netprofit_yoy")
            sleep_throttle()
            if df is None or df.empty:
                print(f"  [{idx}/{len(top_codes)}] {code} 无财务数据")
                continue
            sys.path.insert(0, str(ROOT))
            from housequant.store import SCHEMA
            from housequant.contracts import record_financials
            from datetime import datetime, timezone
            conn.executescript(SCHEMA)
            records = df.astype(object).where(pd.notna(df), None).to_dict("records")
            record_financials(conn, records, vintage=datetime.now(timezone.utc).isoformat())
            df = df.sort_values("ann_date", na_position="first").drop_duplicates(subset=["ts_code", "end_date"], keep="last")
            n = upsert_df(conn, df.drop(columns=["ann_date"]), "fact_developer_fina")
            total_rows += n
            print(f"  [{idx}/{len(top_codes)}] {code}: {n} 期 "
                  f"[{df['end_date'].min()} ~ {df['end_date'].max()}]")
        except Exception as e:
            print(f"  [{idx}/{len(top_codes)}] {code} 失败: {e}")
            sleep_throttle()
    return total_rows


# ---------------------------------------------------------------------------
# 汇总
# ---------------------------------------------------------------------------
def print_summary(conn: sqlite3.Connection) -> None:
    print("\n=== 数据汇总 ===")
    tables = ["fact_estate_index_daily", "dim_developer",
              "fact_developer_daily", "fact_developer_fina"]
    for t in tables:
        try:
            n = conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            print(f"  {t:<28} {n:>8} 行")
        except Exception as e:
            print(f"  {t:<28} 查询失败: {e}")
    # 行业指数 PB 范围 (破净分析)
    try:
        row = conn.execute(
            "SELECT MIN(pb), MAX(pb), AVG(pb) FROM fact_estate_index_daily "
            "WHERE ts_code='801181.SI' AND pb IS NOT NULL"
        ).fetchone()
        if row and row[0] is not None:
            print(f"\n  801181.SI PB 范围 (2015至今): "
                  f"min={row[0]:.3f}  max={row[1]:.3f}  avg={row[2]:.3f}")
    except Exception:
        pass


def main() -> None:
    parser = argparse.ArgumentParser(description="地产股数据采集")
    parser.add_argument("--only", choices=["index", "list", "daily", "fina"],
                        help="只运行某一步 (默认全部)")
    parser.add_argument("--top-n", type=int, default=TOP_N_DEFAULT,
                        help=f"头部开发商数量 (默认 {TOP_N_DEFAULT})")
    args = parser.parse_args()

    if not DB_PATH.exists():
        print(f"[error] 数据库不存在: {DB_PATH}")
        sys.exit(1)

    pro = get_pro()
    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA journal_mode = WAL")
    init_db(conn)

    top_codes: list[str] = []

    # 1. 行业指数
    if args.only in (None, "index"):
        fetch_estate_index(conn, pro)
        export_index_preview(conn)

    # 2. 成分股
    if args.only in (None, "list"):
        fetch_developer_list(conn, pro)

    # 3/4 需要 top_codes
    if args.only in (None, "daily", "fina"):
        top_codes = pick_top_developers(conn, pro, args.top_n)
        if not top_codes:
            print("[error] 无法确定头部开发商, 终止")
            conn.close()
            sys.exit(1)

    # 3. 个股日线
    if args.only in (None, "daily"):
        fetch_developer_daily(conn, pro, top_codes)

    # 4. 财务指标
    if args.only in (None, "fina"):
        fetch_developer_fina(conn, pro, top_codes)

    print_summary(conn)
    conn.close()
    print("\n[done] 采集完成 ✅")


if __name__ == "__main__":
    main()
