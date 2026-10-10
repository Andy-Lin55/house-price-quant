-- =============================================================
-- fact_macro_panel 建表语句
-- 依据 docs/DATA_FOUNDATION_DESIGN.md §2.3 宏观层 Schema
-- 主键: (month, city) —— 城市维度 bj/sh, 月度频率
-- =============================================================

CREATE TABLE IF NOT EXISTS fact_macro_panel (
    month               DATE NOT NULL,            -- 月份 (统一为当月1日, YYYY-MM-01)
    city                TEXT NOT NULL,            -- bj / sh
    nbs_price_index_mom REAL,                     -- 统计局70城新房环比 (上月=100)
    nbs_price_index_yoy REAL,                     -- 统计局70城新房同比 (上年同月=100)
    lpr_5y              REAL,                     -- 5年期以上LPR (%)
    first_mortgage_rate REAL,                     -- 首套房贷利率 (%), 估算值见 MACRO_DATA_REPORT
    m2_yoy              REAL,                     -- M2 同比 (%)
    credit_impulse      REAL,                     -- 近12个月社融增量合计 / 近4个季度名义GDP合计 (%)
    land_premium_rate   REAL,                     -- 土地溢价率 (TODO: 数据源未定)
    population_inflow   REAL,                     -- 人口流入 (年度, TODO: 统计年鉴)
    policy_event        TEXT,                     -- 政策事件 (手工维护)
    PRIMARY KEY (month, city)
);

CREATE INDEX IF NOT EXISTS idx_macro_panel_month ON fact_macro_panel(month);
