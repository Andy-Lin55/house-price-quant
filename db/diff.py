#!/usr/bin/env python3
"""增量对比：对比某城市最近两次快照，输出新增/撤牌 hhid 清单。

用法:
    python db/diff.py --city bj                      # 对比最近两次快照
    python db/diff.py --city bj --from 2026-10-03 --to 2026-10-10
    python db/diff.py --city bj --out data/processed/bj_diff_2026-10-10.csv

输出:
    CSV 含列: hhid, status(new/removed), snapshot_date, prev_snapshot_date,
              total_price, unit_price, community, bizcircle, district
    （removed 行的价格字段取自 prev 快照，new 行取自 cur 快照）
"""

from __future__ import annotations

import argparse
import csv
import logging
import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DB_PATH = PROJECT_ROOT / "db" / "house.db"

_INFO_COLS = ("total_price", "unit_price", "community", "bizcircle", "district")


@dataclass
class DiffResult:
    """一次快照对比的结果。"""

    city: str
    snapshot_date: str
    prev_snapshot_date: str
    new_hhids: list[str]
    removed_hhids: list[str]

    @property
    def new_count(self) -> int:
        return len(self.new_hhids)

    @property
    def removed_count(self) -> int:
        return len(self.removed_hhids)


def _snapshot_dates(conn: sqlite3.Connection, city: str) -> list[str]:
    cur = conn.execute(
        "SELECT DISTINCT snapshot_date FROM fact_listing_snapshot WHERE city=? ORDER BY snapshot_date",
        (city,),
    )
    return [r[0] for r in cur.fetchall()]


def _hhids(conn: sqlite3.Connection, city: str, snapshot_date: str) -> set[str]:
    cur = conn.execute(
        "SELECT hhid FROM fact_listing_snapshot WHERE city=? AND snapshot_date=?",
        (city, snapshot_date),
    )
    return {r[0] for r in cur.fetchall()}


def compute_diff(conn: sqlite3.Connection, city: str,
                 to_date: Optional[str] = None,
                 from_date: Optional[str] = None) -> DiffResult:
    """计算两次快照间的新增/撤牌 hhid 集合。

    默认取该城市最近两次快照；也可显式指定 from/to。
    """
    raise ValueError("legacy snapshots have unknown scope/coverage; use v2 run comparison via housequant query")
    dates = _snapshot_dates(conn, city)
    if to_date is None:
        if not dates:
            raise ValueError(f"no snapshots for city={city}")
        to_date = dates[-1]
    if from_date is None:
        earlier = [d for d in dates if d < to_date]
        if not earlier:
            raise ValueError(f"no earlier snapshot before {to_date} for city={city}")
        from_date = earlier[-1]

    cur = _hhids(conn, city, to_date)
    prev = _hhids(conn, city, from_date)
    return DiffResult(
        city=city,
        snapshot_date=to_date,
        prev_snapshot_date=from_date,
        new_hhids=sorted(cur - prev),
        removed_hhids=sorted(prev - cur),
    )


def _info_map(conn: sqlite3.Connection, city: str, snapshot_date: str,
              hhids: list[str]) -> dict[str, tuple]:
    """批量取 hhid 在某快照下的展示字段。"""
    if not hhids:
        return {}
    placeholders = ",".join("?" for _ in hhids)
    cur = conn.execute(
        f"SELECT hhid, {', '.join(_INFO_COLS)} FROM fact_listing_snapshot "
        f"WHERE city=? AND snapshot_date=? AND hhid IN ({placeholders})",
        (city, snapshot_date, *hhids),
    )
    return {r[0]: tuple(r[1:]) for r in cur.fetchall()}


def export_diff_csv(conn: sqlite3.Connection, diff: DiffResult, out_path: Path) -> Path:
    """把 diff 结果写成 CSV。new 行取当期信息，removed 行取上期信息。"""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    new_info = _info_map(conn, diff.city, diff.snapshot_date, diff.new_hhids)
    removed_info = _info_map(conn, diff.city, diff.prev_snapshot_date, diff.removed_hhids)

    with out_path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(
            ["hhid", "status", "snapshot_date", "prev_snapshot_date", *_INFO_COLS]
        )
        for hhid in diff.new_hhids:
            writer.writerow(
                [hhid, "new", diff.snapshot_date, diff.prev_snapshot_date,
                 *new_info.get(hhid, (None,) * len(_INFO_COLS))]
            )
        for hhid in diff.removed_hhids:
            writer.writerow(
                [hhid, "removed", diff.snapshot_date, diff.prev_snapshot_date,
                 *removed_info.get(hhid, (None,) * len(_INFO_COLS))]
            )
    return out_path


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="快照增量对比")
    parser.add_argument("--city", required=True, choices=["bj", "sh"])
    parser.add_argument("--to", dest="to_date", default=None, help="当期快照日期，默认最新")
    parser.add_argument("--from", dest="from_date", default=None, help="对比基准日期，默认次新")
    parser.add_argument("--db", type=Path, default=DB_PATH)
    parser.add_argument("--out", type=Path, default=None,
                        help="输出 CSV 路径，默认 data/processed/{city}_diff_{to}.csv")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    conn = sqlite3.connect(args.db)
    try:
        diff = compute_diff(conn, args.city, args.to_date, args.from_date)
        out = args.out or (
            PROJECT_ROOT / "data" / "processed" / f"{args.city}_diff_{diff.snapshot_date}.csv"
        )
        export_diff_csv(conn, diff, out)
    finally:
        conn.close()

    print(f"[{diff.city}] {diff.prev_snapshot_date} -> {diff.snapshot_date}: "
          f"new={diff.new_count}, removed={diff.removed_count}")
    print(f"OK: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
