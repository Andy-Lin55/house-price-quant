-- 地产股因子数据底座建表语句
-- 严格遵循 docs/ESTATE_STOCK_FACTOR_DESIGN.md
-- 用法: sqlite3 db/house.db < db/estate_init.sql

PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

-- ---------------------------------------------------------------------------
-- 行业指数日表: 房地产开发(801181.SI) + 房地产服务(801183.SI)
-- 用途: A 类行业整体因子 (PE/PB/动量/波动率) —— 房价领先指标
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS fact_estate_index_daily (
    trade_date  DATE NOT NULL,          -- 交易日期 YYYY-MM-DD
    ts_code     TEXT NOT NULL,          -- 指数代码 801181.SI / 801183.SI
    close       REAL,                   -- 收盘点位
    pe          REAL,                   -- 市盈率
    pb          REAL,                   -- 市净率 (破净分析核心字段)
    total_mv    REAL,                   -- 总市值 (万元)
    pct_change  REAL,                   -- 涨跌幅 (%)
    vol         REAL,                   -- 成交量
    amount      REAL,                   -- 成交额
    created_ts  TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (trade_date, ts_code)
);

CREATE INDEX IF NOT EXISTS idx_estate_idx_code ON fact_estate_index_daily (ts_code, trade_date);

-- ---------------------------------------------------------------------------
-- 开发商维度表: 房地产开发行业 102 家成分股
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS dim_developer (
    ts_code    TEXT PRIMARY KEY,        -- 股票代码 000002.SZ
    name       TEXT NOT NULL,           -- 股票名称 万科A
    l2_name    TEXT,                    -- 二级行业名 房地产开发
    in_date    TEXT,                    -- 纳入日期
    is_new     TEXT,                    -- 是否最新成分 Y/N
    created_ts TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- ---------------------------------------------------------------------------
-- 开发商个股日表: daily + daily_basic 合并
-- 用途: B/C 类因子 (暴雷信号/动量/估值/情绪)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS fact_developer_daily (
    trade_date    DATE NOT NULL,        -- 交易日期
    ts_code       TEXT NOT NULL,        -- 股票代码
    close         REAL,                 -- 收盘价 (元)
    pct_chg       REAL,                 -- 涨跌幅 (%)
    pe            REAL,                 -- 市盈率
    pb            REAL,                 -- 市净率
    ps            REAL,                 -- 市销率
    turnover_rate REAL,                 -- 换手率 (%)
    total_mv      REAL,                 -- 总市值 (万元)
    created_ts    TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (trade_date, ts_code)
);

CREATE INDEX IF NOT EXISTS idx_dev_daily_code ON fact_developer_daily (ts_code, trade_date);

-- ---------------------------------------------------------------------------
-- 开发商财务指标表: fina_indicator 季报
-- 用途: 基本面质量/暴雷风险因子 (ROE/资产负债率)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS fact_developer_fina (
    ts_code            TEXT NOT NULL,   -- 股票代码
    end_date           TEXT NOT NULL,   -- 报告期 20240331
    roe                REAL,            -- 净资产收益率 (%)
    grossprofit_margin REAL,            -- 销售毛利率 (%)
    debt_to_assets     REAL,            -- 资产负债率 (%)
    netprofit_yoy      REAL,            -- 净利润同比增长率 (%)
    created_ts         TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (ts_code, end_date)
);

CREATE INDEX IF NOT EXISTS idx_dev_fina_code ON fact_developer_fina (ts_code, end_date);
