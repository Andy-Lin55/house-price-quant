#!/usr/bin/env python3
"""清洗 raw CSV 并写入 SQLite 的 fact_listing_snapshot 表。

流程:
    1. 读 data/raw/{city}/{date}.csv
    2. 标准化字段（价格/面积数值化、楼层解析、建成年代校验、district 兜底）
    3. UPSERT 进 fact_listing_snapshot（主键 snapshot_date+hhid）
    4. 更新 meta_snapshot_log（含相对上次快照的 new/removed 统计）

用法:
    python crawler/normalize.py --city bj --date 2026-10-10
    python crawler/normalize.py --city bj            # 默认取该城市最新 raw CSV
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
INIT_SQL = PROJECT_ROOT / "db" / "init.sql"
RAW_DIR = PROJECT_ROOT / "data" / "raw"

# 板块→区映射在爬虫侧已做一道；这里保留兜底导入，避免循环依赖时的硬失败。
try:
    sys.path.insert(0, str(PROJECT_ROOT / "crawler"))
    from lianjia_snapshot import BIZCIRCLE_TO_DISTRICT
except ImportError:  # pragma: no cover - 防御
    BIZCIRCLE_TO_DISTRICT = {"bj": {}, "sh": {}}

_FLOOR_TOTAL_RE = re.compile(r"共(\d+)层")
_YEAR_MIN, _YEAR_MAX = 1900, date.today().year


@dataclass
class NormalizedRow:
    """与 fact_listing_snapshot 列一一对应的标准化行。"""

    snapshot_date: str
    hhid: str
    city: str
    district: Optional[str]
    bizcircle: Optional[str]
    community: Optional[str]
    total_price: Optional[float]
    unit_price: Optional[float]
    layout: Optional[str]
    area: Optional[float]
    orientation: Optional[str]
    fitment: Optional[str]
    floor_info: Optional[str]
    build_year: Optional[int]
    tax_status: Optional[str]
    follow_count: Optional[int]
    days_on_market: Optional[int]
    longitude: Optional[float]
    latitude: Optional[float]
    crawl_ts: str


# ---------------------------------------------------------------------------
# 字段标准化
# ---------------------------------------------------------------------------


def _to_float(value: object) -> Optional[float]:
    """宽松数值转换：空串/None/'None' 返回 None，非法值返回 None。"""
    if value is None:
        return None
    s = str(value).strip().replace(",", "")
    if s in ("", "None", "null", "暂无数据"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _to_int(value: object) -> Optional[int]:
    f = _to_float(value)
    return int(f) if f is not None else None


def _norm_text(value: object) -> Optional[str]:
    if value is None:
        return None
    s = str(value).strip()
    return s if s and s not in ("None", "暂无数据") else None


def _norm_build_year(value: object) -> Optional[int]:
    year = _to_int(value)
    if year is None or not (_YEAR_MIN <= year <= _YEAR_MAX):
        return None
    return year


def normalize_floor_info(floor_info: Optional[str]) -> tuple[Optional[str], Optional[int]]:
    """解析楼层文本为 (楼层段, 总层数)。

    "中楼层(共16层)" -> ("中楼层", 16)
    "6层"            -> ("6层", None)   # 无总层数信息
    """
    if not floor_info:
        return None, None
    s = floor_info.strip()
    m = _FLOOR_TOTAL_RE.search(s)
    total = int(m.group(1)) if m else None
    segment = re.sub(r"\(共\d+层\)", "", s).strip() or None
    return segment, total


def normalize_row(raw: dict[str, str], city: str, snapshot_date: str) -> NormalizedRow:
    """把一行 raw CSV dict 标准化为 NormalizedRow。"""
    district = _norm_text(raw.get("district"))
    bizcircle = _norm_text(raw.get("bizcircle"))
    if not district and bizcircle:
        district = BIZCIRCLE_TO_DISTRICT.get(city, {}).get(bizcircle)

    floor_info = _norm_text(raw.get("floor_info"))
    # floor_info 原样入库（Schema 就是 TEXT 全量），segment/total 派生字段二期再拆。

    crawl_ts = _norm_text(raw.get("crawl_ts")) or datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    return NormalizedRow(
        snapshot_date=snapshot_date,
        hhid=str(raw.get("hhid", "")).strip(),
        city=city,
        district=district,
        bizcircle=bizcircle,
        community=_norm_text(raw.get("community")),
        total_price=_to_float(raw.get("total_price")),
        unit_price=_to_float(raw.get("unit_price")),
        layout=_norm_text(raw.get("layout")),
        area=_to_float(raw.get("area")),
        orientation=_norm_text(raw.get("orientation")),
        fitment=_norm_text(raw.get("fitment")),
        floor_info=floor_info,
        build_year=_norm_build_year(raw.get("build_year")),
        tax_status=_norm_text(raw.get("tax_status")),
        follow_count=_to_int(raw.get("follow_count")),
        days_on_market=_to_int(raw.get("days_on_market")),
        longitude=_to_float(raw.get("longitude")),
        latitude=_to_float(raw.get("latitude")),
        crawl_ts=crawl_ts,
    )


# ---------------------------------------------------------------------------
# 质量校验（轻量 QC：统计缺失率，不拦截）
# ---------------------------------------------------------------------------


def qc_report(rows: list[NormalizedRow]) -> dict[str, float]:
    """返回关键字段非空率（0-1），用于日志与 meta_snapshot_log 的质量参考。"""
    n = len(rows)
    if n == 0:
        return {}
    fields: dict[str, int] = {
        "total_price": sum(r.total_price is not None for r in rows),
        "unit_price": sum(r.unit_price is not None for r in rows),
        "area": sum(r.area is not None for r in rows),
        "follow_count": sum(r.follow_count is not None for r in rows),
        "days_on_market": sum(r.days_on_market is not None for r in rows),
        "district": sum(bool(r.district) for r in rows),
        "build_year": sum(r.build_year is not None for r in rows),
    }
    return {k: round(v / n, 4) for k, v in fields.items()}


# ---------------------------------------------------------------------------
# 数据库
# ---------------------------------------------------------------------------


def ensure_db(conn: sqlite3.Connection) -> None:
    """若表不存在则执行 init.sql 建表。"""
    cur = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='fact_listing_snapshot'"
    )
    if cur.fetchone() is None:
        conn.executescript(INIT_SQL.read_text(encoding="utf-8"))
        conn.commit()


_UPSERT_SQL = """
INSERT INTO fact_listing_snapshot (
    snapshot_date, hhid, city, district, bizcircle, community,
    total_price, unit_price, layout, area, orientation, fitment,
    floor_info, build_year, tax_status, follow_count, days_on_market,
    longitude, latitude, crawl_ts
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
ON CONFLICT(snapshot_date, hhid) DO UPDATE SET
    city=excluded.city, district=excluded.district, bizcircle=excluded.bizcircle,
    community=excluded.community, total_price=excluded.total_price,
    unit_price=excluded.unit_price, layout=excluded.layout, area=excluded.area,
    orientation=excluded.orientation, fitment=excluded.fitment,
    floor_info=excluded.floor_info, build_year=excluded.build_year,
    tax_status=excluded.tax_status, follow_count=excluded.follow_count,
    days_on_market=excluded.days_on_market, crawl_ts=excluded.crawl_ts
"""


def _prev_snapshot_date(conn: sqlite3.Connection, city: str, snapshot_date: str) -> Optional[str]:
    cur = conn.execute(
        "SELECT MAX(snapshot_date) FROM fact_listing_snapshot WHERE city=? AND snapshot_date<?",
        (city, snapshot_date),
    )
    row = cur.fetchone()
    return row[0] if row and row[0] else None


def _hhid_set(conn: sqlite3.Connection, city: str, snapshot_date: str) -> set[str]:
    cur = conn.execute(
        "SELECT hhid FROM fact_listing_snapshot WHERE city=? AND snapshot_date=?",
        (city, snapshot_date),
    )
    return {r[0] for r in cur.fetchall()}


def load_to_db(rows: list[NormalizedRow], conn: sqlite3.Connection,
               crawl_duration_sec: float = 0.0, status: str = "success",
               error_log: Optional[str] = None) -> dict[str, int]:
    """UPSERT 快照行并更新 meta_snapshot_log。返回统计信息。"""
    raise ValueError("legacy snapshot writer disabled; import via v2 transactional Store")
    if not rows:
        raise ValueError("no rows to load")
    city, snapshot_date = rows[0].city, rows[0].snapshot_date

    prev_date = _prev_snapshot_date(conn, city, snapshot_date)
    prev_hhids = _hhid_set(conn, city, prev_date) if prev_date else set()
    cur_hhids = {r.hhid for r in rows}
    new_count = len(cur_hhids - prev_hhids) if prev_date else 0
    removed_count = len(prev_hhids - cur_hhids) if prev_date else 0

    with conn:
        conn.executemany(
            _UPSERT_SQL,
            [
                (
                    r.snapshot_date, r.hhid, r.city, r.district, r.bizcircle, r.community,
                    r.total_price, r.unit_price, r.layout, r.area, r.orientation, r.fitment,
                    r.floor_info, r.build_year, r.tax_status, r.follow_count, r.days_on_market,
                    r.longitude, r.latitude, r.crawl_ts,
                )
                for r in rows
            ],
        )
        conn.execute(
            """
            INSERT INTO meta_snapshot_log (
                snapshot_date, city, row_count, new_hhid_count, removed_hhid_count,
                crawl_duration_sec, status, error_log
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(snapshot_date, city) DO UPDATE SET
                row_count=excluded.row_count,
                new_hhid_count=excluded.new_hhid_count,
                removed_hhid_count=excluded.removed_hhid_count,
                crawl_duration_sec=excluded.crawl_duration_sec,
                status=excluded.status,
                error_log=excluded.error_log,
                created_ts=CURRENT_TIMESTAMP
            """,
            (
                snapshot_date, city, len(rows), new_count, removed_count,
                round(crawl_duration_sec, 2), status, error_log,
            ),
        )

    return {
        "row_count": len(rows),
        "new_hhid_count": new_count,
        "removed_hhid_count": removed_count,
        "prev_snapshot": prev_date or "",
    }


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------


def latest_raw_csv(city: str) -> Path:
    """取某城市最新的 raw CSV。"""
    city_dir = RAW_DIR / city
    if not city_dir.is_dir():
        raise FileNotFoundError(f"raw dir not found: {city_dir}")
    files=[]
    for candidate in city_dir.glob("*.csv"):
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:_pg\d+-\d+)?",candidate.stem):continue
        with candidate.open(encoding="utf-8-sig",newline="") as f:
            if {"hhid","total_price","area"} <= set(csv.DictReader(f).fieldnames or []):files.append(candidate)
    if not files:raise FileNotFoundError("no listing-schema CSV; specify an explicit input")
    return sorted(files,key=lambda p:(p.stem[:10],p.stat().st_mtime_ns,p.name))[-1]


def run(city: str, snapshot_date: Optional[str] = None,
        db_path: Path = DB_PATH, *, input_csv: Optional[Path] = None) -> dict[str, object]:
    """Compatibility entry point: explicit v2 import, legacy coverage remains unknown."""
    sys.path.insert(0,str(PROJECT_ROOT))
    from housequant.store import Store
    csv_path=input_csv or (RAW_DIR/city/f"{snapshot_date}.csv" if snapshot_date else latest_raw_csv(city))
    if not csv_path.is_file():raise FileNotFoundError(csv_path)
    day=snapshot_date or csv_path.stem[:10]
    date.fromisoformat(day)
    store=Store(db_path)
    rid=store.import_csv(csv_path,dataset="listing",city=city,snapshot_date=day)
    return {"run_id":rid,"status":store.get_run(rid)["status"],"row_count":len(store.rows(rid)),"csv":str(csv_path),"coverage":"unknown"}


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="清洗 raw CSV 入库 SQLite")
    parser.add_argument("--city", required=True, choices=["bj", "sh"])
    parser.add_argument("--date", default=None, help="快照日期 YYYY-MM-DD，默认最新 raw CSV")
    parser.add_argument("--db", type=Path, default=DB_PATH)
    parser.add_argument("--input", type=Path, default=None, help="明确指定挂牌 CSV；推荐使用新 CLI import-csv")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    stats = run(args.city, args.date, args.db, input_csv=args.input)
    print(f"OK: {stats}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
