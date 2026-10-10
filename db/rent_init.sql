-- 京沪租金数据 — 租房挂牌快照建表语句
-- 用途：租金回报率价值因子（rental_yield = 年租金 / 挂牌总价，房产版 EP）
-- 用法: sqlite3 db/house.db < db/rent_init.sql

PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

-- ---------------------------------------------------------------------------
-- 微观层: 租房挂牌快照事实表
-- 主键 (snapshot_date, hhid) 与 fact_listing_snapshot 对齐，支持 Repeat-Sales
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS fact_rent_snapshot (
    snapshot_date  DATE      NOT NULL,           -- 快照日期 YYYY-MM-DD
    hhid           TEXT      NOT NULL,           -- 房源唯一ID（BJxxxx / SHxxxx）
    city           TEXT      NOT NULL,           -- bj / sh
    district       TEXT,                          -- 行政区（朝阳/海淀...）
    bizcircle      TEXT,                          -- 板块（三里屯/望京...）
    community      TEXT,                          -- 小区名
    rent_price     REAL,                          -- 月租金（元/月）
    layout         TEXT,                          -- 户型（2室1厅 / 1室0厅...）
    area           REAL,                          -- 建筑面积（平）
    orientation    TEXT,                          -- 朝向
    floor          TEXT,                          -- 楼层（中楼层（18层）原始文本）
    rent_type      TEXT,                          -- 整租 / 合租（从标题解析）
    link           TEXT,                          -- 详情页链接
    crawl_ts       TIMESTAMP NOT NULL,            -- 抓取时间戳
    PRIMARY KEY (snapshot_date, hhid)
);

CREATE INDEX IF NOT EXISTS idx_rent_hhid       ON fact_rent_snapshot (hhid);
CREATE INDEX IF NOT EXISTS idx_rent_city_date  ON fact_rent_snapshot (city, snapshot_date);
CREATE INDEX IF NOT EXISTS idx_rent_bizcircle  ON fact_rent_snapshot (city, bizcircle);
CREATE INDEX IF NOT EXISTS idx_rent_district   ON fact_rent_snapshot (city, district);
CREATE INDEX IF NOT EXISTS idx_rent_community  ON fact_rent_snapshot (community);

-- ---------------------------------------------------------------------------
-- 元数据层: 租房切片抓取日志
-- 记录每个切片（bizcircle × 价位段 × 户型）的抓取结果与风控命中情况
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS meta_rent_slice_log (
    snapshot_date  DATE NOT NULL,                -- 快照日期
    city           TEXT NOT NULL,                -- 城市
    slice_key      TEXT NOT NULL,                -- 切片标识，如 "wangjing1/rp3/l1"
    url            TEXT,                         -- 实际请求 URL
    http_status    INTEGER,                      -- HTTP 状态码
    records        INTEGER DEFAULT 0,            -- 解析到的记录数
    blocked        INTEGER DEFAULT 0,            -- 是否被风控拦截（302 到 login/captcha）
    block_target   TEXT,                         -- 重定向目标（login / captcha URL）
    crawl_ts       TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (snapshot_date, city, slice_key)
);

-- ---------------------------------------------------------------------------
-- 派生视图: v_rent_by_bizcircle
-- 板块级租金中位数/均值 → 供与 fact_listing_snapshot 联算租金回报率
-- 中位数用窗口函数 ROW_NUMBER 计算（SQLite 无内置 median）。
-- ---------------------------------------------------------------------------
CREATE VIEW IF NOT EXISTS v_rent_by_bizcircle AS
WITH ranked AS (
    SELECT
        city, district, bizcircle, snapshot_date, rent_price, area,
        ROW_NUMBER() OVER (
            PARTITION BY city, bizcircle, snapshot_date ORDER BY rent_price
        ) AS rn,
        COUNT(*) OVER (
            PARTITION BY city, bizcircle, snapshot_date
        ) AS cnt
    FROM fact_rent_snapshot
    WHERE rent_price IS NOT NULL AND bizcircle IS NOT NULL AND bizcircle <> ''
),
median AS (
    -- 偶数取中间两行均值，奇数取正中一行
    SELECT city, district, bizcircle, snapshot_date, cnt,
           AVG(rent_price) AS median_rent_price
    FROM ranked
    WHERE rn IN ((cnt + 1) / 2, (cnt + 2) / 2)
    GROUP BY city, district, bizcircle, snapshot_date, cnt
),
agg AS (
    SELECT city, bizcircle, snapshot_date,
           COUNT(*)                                   AS listing_count,
           ROUND(AVG(rent_price), 0)                  AS avg_rent_price,
           ROUND(AVG(area), 1)                        AS avg_area,
           ROUND(AVG(rent_price / NULLIF(area, 0)), 1) AS avg_rent_per_sqm
    FROM fact_rent_snapshot
    WHERE rent_price IS NOT NULL AND bizcircle IS NOT NULL AND bizcircle <> ''
    GROUP BY city, bizcircle, snapshot_date
)
SELECT
    m.city, m.district, m.bizcircle, m.snapshot_date,
    a.listing_count, a.avg_rent_price,
    ROUND(m.median_rent_price, 0) AS median_rent_price,
    a.avg_area, a.avg_rent_per_sqm
FROM median m
JOIN agg a
  ON a.city = m.city AND a.bizcircle = m.bizcircle
 AND a.snapshot_date = m.snapshot_date;

-- ---------------------------------------------------------------------------
-- 派生视图: v_rental_yield
-- 板块级租金回报率 = 板块年租金中位数 / 板块挂牌总价中位数（万 → 元）
-- 仅当同一 (city, bizcircle, snapshot_date) 两侧都有数据时才有值。
-- ---------------------------------------------------------------------------
CREATE VIEW IF NOT EXISTS v_rental_yield AS
WITH rent_ranked AS (
    SELECT city, bizcircle, snapshot_date, rent_price,
           ROW_NUMBER() OVER (PARTITION BY city, bizcircle, snapshot_date
                              ORDER BY rent_price) AS rn,
           COUNT(*) OVER (PARTITION BY city, bizcircle, snapshot_date) AS cnt
    FROM fact_rent_snapshot
    WHERE rent_price IS NOT NULL AND bizcircle IS NOT NULL AND bizcircle <> ''
),
rent_median AS (
    SELECT city, bizcircle, snapshot_date, cnt AS rent_n,
           AVG(rent_price) AS median_rent
    FROM rent_ranked
    WHERE rn IN ((cnt + 1) / 2, (cnt + 2) / 2)
    GROUP BY city, bizcircle, snapshot_date, cnt
),
list_ranked AS (
    SELECT city, bizcircle, snapshot_date, total_price,
           ROW_NUMBER() OVER (PARTITION BY city, bizcircle, snapshot_date
                              ORDER BY total_price) AS rn,
           COUNT(*) OVER (PARTITION BY city, bizcircle, snapshot_date) AS cnt
    FROM fact_listing_snapshot
    WHERE total_price IS NOT NULL AND bizcircle IS NOT NULL AND bizcircle <> ''
),
list_median AS (
    SELECT city, bizcircle, snapshot_date, cnt AS list_n,
           AVG(total_price) AS median_total_price_wan
    FROM list_ranked
    WHERE rn IN ((cnt + 1) / 2, (cnt + 2) / 2)
    GROUP BY city, bizcircle, snapshot_date, cnt
)
SELECT
    rm.city,
    rm.bizcircle,
    rm.snapshot_date,
    rm.rent_n,
    lm.list_n,
    ROUND(rm.median_rent, 0)                AS median_rent_monthly,
    ROUND(lm.median_total_price_wan, 1)     AS median_total_price_wan,
    -- 年租金回报率（%）= 月租金 * 12 / (总价万 * 10000) * 100
    ROUND(rm.median_rent * 12.0 / (lm.median_total_price_wan * 10000.0) * 100.0, 3)
                                            AS rental_yield_pct
FROM rent_median rm
JOIN list_median lm
  ON lm.city = rm.city AND lm.bizcircle = rm.bizcircle
 AND lm.snapshot_date = rm.snapshot_date;
