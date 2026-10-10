#!/usr/bin/env python3
"""
将 macro_sync.py 采集的宏观因子写入 SQLite db/house.db 的 fact_macro_panel 表。

运行方式:
  uv run python crawler/load_macro.py

流程:
  1. 若 db/house.db 尚无 fact_macro_panel 表, 执行 db/macro_init.sql 建表
  2. 幂等执行 db/macro_migration_v2.sql (任务2 新增列; 先 PRAGMA 检查列存在性)
  3. 读取 data/macro/macro_factors.csv
  4. INSERT OR REPLACE 写入 (主键 month+city, 幂等可重跑)
     注意: 全国口径因子 (climate/m1/剪刀差/fai) 对 bj/sh 行填相同值
  5. 输出 data/macro/macro_panel_v2_preview.csv (库内全量面板预览)
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "db" / "house.db"
INIT_SQL = ROOT / "db" / "macro_init.sql"
MIGRATION_V2_SQL = ROOT / "db" / "macro_migration_v2.sql"
FACTORS_CSV = ROOT / "data" / "macro" / "macro_factors.csv"
PREVIEW_CSV = ROOT / "data" / "macro" / "macro_panel_v2_preview.csv"

COLUMNS = [
    "month", "city",
    # v1 (任务C)
    "nbs_price_index_mom", "nbs_price_index_yoy",
    "lpr_5y", "first_mortgage_rate", "m2_yoy", "credit_impulse",
    # v2 (任务2 新增)
    "nbs_secondhand_index_mom", "nbs_secondhand_index_yoy",
    "nbs_secondhand_index_fixed",
    "real_estate_climate_idx", "m1_yoy", "m1_m2_scissors", "fai_yoy",
    # P2 占位
    "land_premium_rate", "population_inflow", "policy_event",
]


def apply_migration_v2(conn: sqlite3.Connection) -> None:
    """逐条执行 migration v2 的 ALTER TABLE; 已存在的列跳过 (幂等)。"""
    existing = {row[1] for row in conn.execute("PRAGMA table_info(fact_macro_panel)")}
    script = MIGRATION_V2_SQL.read_text(encoding="utf-8")
    applied, skipped = 0, 0
    for stmt in script.split(";"):
        if "ADD COLUMN" not in stmt.upper():
            continue
        # 去掉语句内的行注释, 再解析列名
        lines = [ln for ln in stmt.splitlines() if not ln.strip().startswith("--")]
        clean = " ".join(lines).strip()
        if not clean.upper().startswith("ALTER TABLE"):
            continue
        col = clean.split("ADD COLUMN", 1)[1].strip().split()[0]
        if col in existing:
            skipped += 1
            continue
        conn.execute(clean)
        applied += 1
    conn.commit()
    print(f"[migrate] v2: 新增 {applied} 列, 跳过已存在 {skipped} 列")


def main() -> None:
    if not FACTORS_CSV.exists():
        sys.exit(f"[load] 未找到 {FACTORS_CSV}, 请先运行 crawler/macro_sync.py")

    df = pd.read_csv(FACTORS_CSV, dtype={"month": str, "city": str})
    df = df[COLUMNS]
    # pandas NaN -> None, 保证写入 SQL NULL
    df = df.astype(object).where(pd.notna(df), None)

    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    try:
        conn.executescript(INIT_SQL.read_text(encoding="utf-8"))
        apply_migration_v2(conn)

        placeholders = ",".join("?" * len(COLUMNS))
        sql = (f"INSERT OR REPLACE INTO fact_macro_panel "
               f"({','.join(COLUMNS)}) VALUES ({placeholders})")
        conn.executemany(sql, df.itertuples(index=False, name=None))
        conn.commit()
        print(f"[load] 写入 {len(df)} 行 -> {DB_PATH} :: fact_macro_panel")

        panel = pd.read_sql_query(
            "SELECT * FROM fact_macro_panel ORDER BY month, city", conn)
        PREVIEW_CSV.parent.mkdir(parents=True, exist_ok=True)
        panel.to_csv(PREVIEW_CSV, index=False, encoding="utf-8-sig")
        print(f"[load] 预览导出 {PREVIEW_CSV}  rows={len(panel)}")
        cov = panel.notna().sum().to_dict()
        for c, n in cov.items():
            if c not in ("month", "city"):
                print(f"        {c:<26} 非空 {n:>4} / {len(panel)} 行")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
