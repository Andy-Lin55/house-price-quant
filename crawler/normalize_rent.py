#!/usr/bin/env python3
"""清洗租房 raw CSV 并写入 SQLite 的 fact_rent_snapshot 表，输出板块租金中位数。

流程:
    1. 读 data/raw/{city}/rent_{date}.csv
    2. 标准化字段（rent_price/area 数值化、district 兜底）
    3. UPSERT 进 fact_rent_snapshot（主键 snapshot_date+hhid）
    4. 记录 meta_rent_slice_log（若有 rent_{date}.slices.csv）
    5. 板块级租金中位数汇总 → data/raw/{city}/rent_by_bizcircle_{date}.csv

用法:
    uv run --with pandas python crawler/normalize_rent.py --city bj
    uv run --with pandas python crawler/normalize_rent.py --city bj --date 2026-10-10
"""

from __future__ import annotations

import argparse
import csv
import logging
import re
import sqlite3
import sys
import time
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DB_PATH = PROJECT_ROOT / "db" / "house.db"
RENT_INIT_SQL = PROJECT_ROOT / "db" / "rent_init.sql"
RAW_DIR = PROJECT_ROOT / "data" / "raw"

sys.path.insert(0, str(PROJECT_ROOT / "crawler"))
try:
    from lianjia_snapshot import BIZCIRCLE_TO_DISTRICT
except ImportError:  # pragma: no cover
    BIZCIRCLE_TO_DISTRICT = {"bj": {}, "sh": {}}

# 合理租金区间（元/月）：京沪单间/整租的常识边界，超出视为解析异常
_RENT_MIN, _RENT_MAX = 300.0, 200000.0
_AREA_MIN, _AREA_MAX = 3.0, 2000.0


@dataclass
class NormalizedRentRow:
    """与 fact_rent_snapshot 列一一对应的标准化行。"""

    snapshot_date: str
    hhid: str
    city: str
    district: Optional[str]
    bizcircle: Optional[str]
    community: Optional[str]
    rent_price: Optional[float]
    layout: Optional[str]
    area: Optional[float]
    orientation: Optional[str]
    floor: Optional[str]
    rent_type: Optional[str]
    link: Optional[str]
    crawl_ts: str

# ---------------------------------------------------------------------------
# 字段标准化
# ---------------------------------------------------------------------------


def _to_float(value: object) -> Optional[float]:
    if value is None:
        return None
    s = str(value).strip().replace(",", "")
    if s in ("", "None", "null", "暂无数据"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _norm_text(value: object) -> Optional[str]:
    if value is None:
        return None
    s = str(value).strip()
    return s if s and s not in ("None", "暂无数据") else None


def _norm_rent(value: object) -> Optional[float]:
    """租金数值化 + 合理区间校验（越界返回 None）。"""
    f = _to_float(value)
    if f is None or not (_RENT_MIN <= f <= _RENT_MAX):
        return None
    return f


def _norm_area(value: object) -> Optional[float]:
    f = _to_float(value)
    if f is None or not (_AREA_MIN <= f <= _AREA_MAX):
        return None
    return f


def normalize_row(raw: dict[str, str], city: str, snapshot_date: str) -> NormalizedRentRow:
    district = _norm_text(raw.get("district"))
    bizcircle = _norm_text(raw.get("bizcircle"))
    if not district and bizcircle:
        district = BIZCIRCLE_TO_DISTRICT.get(city, {}).get(bizcircle)

    crawl_ts = _norm_text(raw.get("crawl_ts")) or datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    return NormalizedRentRow(
        snapshot_date=snapshot_date,
        hhid=str(raw.get("hhid", "")).strip(),
        city=city,
        district=district,
        bizcircle=bizcircle,
        community=_norm_text(raw.get("community")),
        rent_price=_norm_rent(raw.get("rent_price")),
        layout=_norm_text(raw.get("layout")),
        area=_norm_area(raw.get("area")),
        orientation=_norm_text(raw.get("orientation")),
        floor=_norm_text(raw.get("floor")),
        rent_type=_norm_text(raw.get("rent_type")),
        link=_norm_text(raw.get("link")),
        crawl_ts=crawl_ts,
    )

# ---------------------------------------------------------------------------
# QC
# ---------------------------------------------------------------------------


def qc_report(rows: list[NormalizedRentRow]) -> dict[str, float]:
    n = len(rows)
    if n == 0:
        return {}
    fields: dict[str, int] = {
        "rent_price": sum(r.rent_price is not None for r in rows),
        "area": sum(r.area is not None for r in rows),
        "layout": sum(bool(r.layout) for r in rows),
        "bizcircle": sum(bool(r.bizcircle) for r in rows),
        "district": sum(bool(r.district) for r in rows),
        "community": sum(bool(r.community) for r in rows),
    }
    return {k: round(v / n, 4) for k, v in fields.items()}

# ---------------------------------------------------------------------------
# 数据库
# ---------------------------------------------------------------------------


def ensure_db(conn: sqlite3.Connection) -> None:
    cur = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='fact_rent_snapshot'"
    )
    if cur.fetchone() is None:
        conn.executescript(RENT_INIT_SQL.read_text(encoding="utf-8"))
        conn.commit()


_UPSERT_SQL = """
INSERT INTO fact_rent_snapshot (
    snapshot_date, hhid, city, district, bizcircle, community,
    rent_price, layout, area, orientation, floor, rent_type, link, crawl_ts
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
ON CONFLICT(snapshot_date, hhid) DO UPDATE SET
    city=excluded.city, district=excluded.district, bizcircle=excluded.bizcircle,
    community=excluded.community, rent_price=excluded.rent_price,
    layout=excluded.layout, area=excluded.area, orientation=excluded.orientation,
    floor=excluded.floor, rent_type=excluded.rent_type, link=excluded.link,
    crawl_ts=excluded.crawl_ts
"""


def load_to_db(rows: list[NormalizedRentRow], conn: sqlite3.Connection) -> dict[str, int]:
    if not rows:
        raise ValueError("no rows to load")
    with conn:
        conn.executemany(
            _UPSERT_SQL,
            [
                (
                    r.snapshot_date, r.hhid, r.city, r.district, r.bizcircle, r.community,
                    r.rent_price, r.layout, r.area, r.orientation, r.floor,
                    r.rent_type, r.link, r.crawl_ts,
                )
                for r in rows
            ],
        )
    return {"row_count": len(rows)}


def load_slice_log(slice_csv: Path, city: str, snapshot_date: str,
                   conn: sqlite3.Connection) -> int:
    """把 rent_{date}.slices.csv 写入 meta_rent_slice_log。返回写入行数。"""
    if not slice_csv.is_file():
        return 0
    n = 0
    with slice_csv.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        with conn:
            for row in reader:
                conn.execute(
                    """
                    INSERT INTO meta_rent_slice_log (
                        snapshot_date, city, slice_key, url, http_status,
                        records, blocked, block_target
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(snapshot_date, city, slice_key) DO UPDATE SET
                        url=excluded.url, http_status=excluded.http_status,
                        records=excluded.records, blocked=excluded.blocked,
                        block_target=excluded.block_target
                    """,
                    (
                        snapshot_date, city, row.get("slice_key", ""),
                        row.get("url", ""),
                        int(row.get("http_status") or 0),
                        int(row.get("records") or 0),
                        int(row.get("blocked") or 0),
                        row.get("block_target", ""),
                    ),
                )
                n += 1
    return n

# ---------------------------------------------------------------------------
# 板块租金中位数汇总
# ---------------------------------------------------------------------------


def _median(xs: list[float]) -> Optional[float]:
    xs = sorted(xs)
    n = len(xs)
    if n == 0:
        return None
    mid = n // 2
    return xs[mid] if n % 2 == 1 else (xs[mid - 1] + xs[mid]) / 2.0


def summarize_by_bizcircle(rows: list[NormalizedRentRow], city: str,
                           snapshot_date: str, out_dir: Path) -> Path:
    """板块级租金中位数/均值/单平租金汇总，写 CSV。返回路径。"""
    groups: dict[tuple[str, str], list[NormalizedRentRow]] = {}
    for r in rows:
        if r.rent_price is None or not r.bizcircle:
            continue  # 公寓类房源无板块归属，不进板块汇总
        key = (r.district or "", r.bizcircle)
        groups.setdefault(key, []).append(r)

    out_path = out_dir / city / f"rent_by_bizcircle_{snapshot_date}.csv"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow([
            "city", "district", "bizcircle", "snapshot_date", "listing_count",
            "median_rent_price", "avg_rent_price", "avg_area", "avg_rent_per_sqm",
        ])
        for (district, bizcircle), rs in sorted(groups.items()):
            rents = [r.rent_price for r in rs if r.rent_price is not None]
            areas = [r.area for r in rs if r.area is not None]
            per_sqm = [r.rent_price / r.area for r in rs
                       if r.rent_price is not None and r.area]
            writer.writerow([
                city, district, bizcircle, snapshot_date, len(rs),
                round(_median(rents) or 0, 0),
                round(sum(rents) / len(rents), 0) if rents else "",
                round(sum(areas) / len(areas), 1) if areas else "",
                round(sum(per_sqm) / len(per_sqm), 1) if per_sqm else "",
            ])
    logging.info("bizcircle summary: %d groups -> %s", len(groups), out_path)
    return out_path

# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------


def latest_rent_csv(city: str) -> Path:
    city_dir = RAW_DIR / city
    if not city_dir.is_dir():
        raise FileNotFoundError(f"raw dir not found: {city_dir}")
    files = sorted(p for p in city_dir.glob("rent_*.csv")
                   if not p.name.endswith(".slices.csv")
                   and "by_bizcircle" not in p.name)
    if not files:
        raise FileNotFoundError(f"no rent csv under {city_dir}")
    return files[-1]


def run(city: str, snapshot_date: Optional[str] = None,
        db_path: Path = DB_PATH) -> dict[str, object]:
    t0 = time.time()
    if snapshot_date:
        csv_path = RAW_DIR / city / f"rent_{snapshot_date}.csv"
        if not csv_path.is_file():
            raise FileNotFoundError(csv_path)
    else:
        csv_path = latest_rent_csv(city)
        snapshot_date = csv_path.stem.replace("rent_", "")

    logging.info("normalize rent %s (snapshot_date=%s)", csv_path, snapshot_date)

    rows: list[NormalizedRentRow] = []
    with csv_path.open(encoding="utf-8-sig", newline="") as f:
        for raw in csv.DictReader(f):
            if not raw.get("hhid"):
                continue
            rows.append(normalize_row(raw, city, snapshot_date))

    report = qc_report(rows)
    logging.info("QC non-null rates: %s", report)

    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    try:
        ensure_db(conn)
        stats = load_to_db(rows, conn)
        slice_csv = csv_path.with_suffix(".slices.csv")
        n_slices = load_slice_log(slice_csv, city, snapshot_date, conn)
        stats["slice_log_rows"] = n_slices
    finally:
        conn.close()

    summary_path = summarize_by_bizcircle(rows, city, snapshot_date, RAW_DIR)

    stats["qc"] = report
    stats["csv"] = str(csv_path)
    stats["summary_csv"] = str(summary_path)
    stats["elapsed_sec"] = round(time.time() - t0, 2)
    return stats


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="清洗租房 raw CSV 入库 SQLite")
    parser.add_argument("--city", required=True, choices=["bj", "sh"])
    parser.add_argument("--date", default=None, help="快照日期 YYYY-MM-DD，默认最新 rent CSV")
    parser.add_argument("--db", type=Path, default=DB_PATH)
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    stats = run(args.city, args.date, args.db)
    print(f"OK: {stats}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
