-- 京沪房价量化研究 — 数据底座建表语句
-- 严格遵循 docs/DATA_FOUNDATION_DESIGN.md v1.0 Schema
-- 用法: sqlite3 db/house.db < db/init.sql

PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

-- ---------------------------------------------------------------------------
-- 微观层: 挂牌快照事实表
-- 主键 (snapshot_date, hhid) 天然支持 Repeat-Sales 与调价分析
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS fact_listing_snapshot (
    snapshot_date  DATE      NOT NULL,           -- 快照日期 YYYY-MM-DD
    hhid           TEXT      NOT NULL,           -- 房源唯一ID
    city           TEXT      NOT NULL,           -- bj / sh
    district       TEXT,                          -- 行政区（朝阳/海淀...）
    bizcircle      TEXT,                          -- 板块（百子湾/望京...）
    community      TEXT,                          -- 小区名
    total_price    REAL,                          -- 挂牌总价（万）
    unit_price     REAL,                          -- 挂牌单价（元/平）
    layout         TEXT,                          -- 户型（2室1厅）
    area           REAL,                          -- 建筑面积（平）
    orientation    TEXT,                          -- 朝向
    fitment        TEXT,                          -- 装修
    floor_info     TEXT,                          -- 楼层（中楼层/共18层）
    build_year     INTEGER,                       -- 建成年代
    tax_status     TEXT,                          -- 满五唯一等
    follow_count   INTEGER,                       -- 关注人数（情绪因子，独家）
    days_on_market INTEGER,                       -- 上架天数（流动性/情绪因子）
    longitude      REAL,                          -- 经度（二期）
    latitude       REAL,                          -- 纬度（二期）
    crawl_ts       TIMESTAMP NOT NULL,            -- 抓取时间戳
    PRIMARY KEY (snapshot_date, hhid)
);

CREATE INDEX IF NOT EXISTS idx_listing_hhid      ON fact_listing_snapshot (hhid);
CREATE INDEX IF NOT EXISTS idx_listing_city_date ON fact_listing_snapshot (city, snapshot_date);
CREATE INDEX IF NOT EXISTS idx_listing_community ON fact_listing_snapshot (community);
CREATE INDEX IF NOT EXISTS idx_listing_district  ON fact_listing_snapshot (city, district);

-- ---------------------------------------------------------------------------
-- 元数据层: 快照血缘表
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS meta_snapshot_log (
    snapshot_date      DATE NOT NULL,             -- 快照日期
    city               TEXT NOT NULL,             -- 城市
    row_count          INTEGER,                   -- 记录数
    new_hhid_count     INTEGER,                   -- 新增挂牌数（相对上次快照）
    removed_hhid_count INTEGER,                   -- 撤牌数（相对上次快照）
    crawl_duration_sec REAL,                      -- 耗时（秒）
    status             TEXT NOT NULL DEFAULT 'success',  -- success/partial/failed
    error_log          TEXT,                      -- 异常信息
    created_ts         TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (snapshot_date, city)
);

-- ---------------------------------------------------------------------------
-- 派生视图: v_price_change
-- 同一 hhid 相邻两次快照的价差/涨跌幅 → 调价动量因子
-- ---------------------------------------------------------------------------
CREATE VIEW IF NOT EXISTS v_price_change AS
WITH ranked AS (
    SELECT
        hhid,
        city,
        snapshot_date,
        total_price,
        unit_price,
        follow_count,
        days_on_market,
        LAG(snapshot_date)  OVER (PARTITION BY hhid ORDER BY snapshot_date) AS prev_snapshot_date,
        LAG(total_price)    OVER (PARTITION BY hhid ORDER BY snapshot_date) AS prev_total_price,
        LAG(unit_price)     OVER (PARTITION BY hhid ORDER BY snapshot_date) AS prev_unit_price
    FROM fact_listing_snapshot
)
SELECT
    hhid,
    city,
    snapshot_date,
    prev_snapshot_date,
    total_price                                                              AS cur_total_price,
    prev_total_price,
    total_price - prev_total_price                                           AS total_price_diff,
    ROUND((total_price - prev_total_price) * 100.0 / prev_total_price, 4)    AS total_price_chg_pct,
    unit_price                                                               AS cur_unit_price,
    prev_unit_price,
    unit_price - prev_unit_price                                             AS unit_price_diff,
    ROUND((unit_price - prev_unit_price) * 100.0 / prev_unit_price, 4)       AS unit_price_chg_pct,
    follow_count,
    days_on_market,
    CAST(julianday(snapshot_date) - julianday(prev_snapshot_date) AS INTEGER) AS days_between_snapshots
FROM ranked
WHERE prev_snapshot_date IS NOT NULL;

-- ---------------------------------------------------------------------------
-- 派生视图: v_listing_turnover
-- hhid 出现/消失 → 挂牌量/撤牌率因子
-- status: 'new'（本期新增）/ 'removed'（本期消失）/ 'kept'（两期都在）
-- 对每城市的相邻两期快照做对比；diff.py 另输出文件级清单。
-- ---------------------------------------------------------------------------
CREATE VIEW IF NOT EXISTS v_listing_turnover AS
WITH dates AS (
    SELECT city, snapshot_date,
           LAG(snapshot_date) OVER (PARTITION BY city ORDER BY snapshot_date) AS prev_date
    FROM (SELECT DISTINCT city, snapshot_date FROM fact_listing_snapshot)
),
pairs AS (
    SELECT city, snapshot_date, prev_date FROM dates WHERE prev_date IS NOT NULL
),
cur AS (
    SELECT p.city, p.snapshot_date, p.prev_date, f.hhid
    FROM pairs p
    JOIN fact_listing_snapshot f
      ON f.city = p.city AND f.snapshot_date = p.snapshot_date
),
prv AS (
    SELECT p.city, p.snapshot_date, p.prev_date, f.hhid
    FROM pairs p
    JOIN fact_listing_snapshot f
      ON f.city = p.city AND f.snapshot_date = p.prev_date
)
SELECT cur.city, cur.snapshot_date, cur.prev_date AS prev_snapshot_date, cur.hhid,
       CASE WHEN prv.hhid IS NULL THEN 'new' ELSE 'kept' END AS status
FROM cur LEFT JOIN prv ON prv.city = cur.city AND prv.snapshot_date = cur.snapshot_date
                      AND prv.hhid = cur.hhid
UNION ALL
SELECT prv.city, prv.snapshot_date, prv.prev_date, prv.hhid, 'removed'
FROM prv LEFT JOIN cur ON cur.city = prv.city AND cur.snapshot_date = prv.snapshot_date
                      AND cur.hhid = prv.hhid
WHERE cur.hhid IS NULL;
