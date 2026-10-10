-- 土地招拍挂成交事实表
-- 任务：土地溢价率供给预期因子
--   premium_rate = (deal_price - start_price) / start_price * 100  （%）
--   floor_price  = deal_price(万元)*10000 / building_area(㎡)      （元/㎡，未直接给出时计算）

CREATE TABLE IF NOT EXISTS fact_land_auction (
    land_id       TEXT PRIMARY KEY,   -- 公告/交易编号；缺失时由 city+deal_date+location 哈希生成
    city          TEXT NOT NULL,      -- bj / sh
    district      TEXT,               -- 区（北京由 county 区划代码映射，上海取"所属区域"）
    location      TEXT,               -- 地块位置 / 地块名称
    deal_date     TEXT,               -- 成交日期 YYYY-MM-DD
    start_price   REAL,               -- 起始价（万元）
    deal_price    REAL,               -- 成交价（万元）
    premium_rate  REAL,               -- 溢价率（%），入库时自动重算
    buyer         TEXT,               -- 竞得人
    usage         TEXT,               -- 土地用途（住宅/商服/工业...原始文本）
    building_area REAL,               -- 规划建筑面积（㎡；上海缺失时由 出让面积*容积率 估算并标注）
    floor_price   REAL,               -- 楼面价（元/㎡）
    source_url    TEXT,               -- 数据来源 URL（列表/详情接口）
    crawl_ts      TEXT                -- 抓取时间 ISO8601
);

CREATE INDEX IF NOT EXISTS idx_land_city_date  ON fact_land_auction(city, deal_date);
CREATE INDEX IF NOT EXISTS idx_land_usage      ON fact_land_auction(usage);
CREATE INDEX IF NOT EXISTS idx_land_district   ON fact_land_auction(city, district);
