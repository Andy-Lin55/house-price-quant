-- =============================================================
-- fact_macro_panel Schema 演进 v2 (任务2: 接入 akshare 新接口)
-- =============================================================
-- 新增 7 列, 全部可空, 不破坏既有 688 行数据:
--   二手住宅价格指数 (统计局70城, 城市口径 bj/sh)
--   国房景气指数 / M1同比 / M1-M2剪刀差 / 固定资产投资同比 (全国口径)
-- 执行方式: sqlite3 db/house.db < db/macro_migration_v2.sql
-- 亦由 crawler/load_macro.py 自动执行 (幂等: 先 PRAGMA 检查列是否存在)
-- =============================================================

ALTER TABLE fact_macro_panel ADD COLUMN nbs_secondhand_index_mom   REAL;  -- 统计局70城二手住宅环比 (上月=100)
ALTER TABLE fact_macro_panel ADD COLUMN nbs_secondhand_index_yoy   REAL;  -- 统计局70城二手住宅同比 (上年同月=100)
ALTER TABLE fact_macro_panel ADD COLUMN nbs_secondhand_index_fixed REAL;  -- 统计局70城二手住宅定基 (⚠️2020-12后停更, 源数据为NaN)
ALTER TABLE fact_macro_panel ADD COLUMN real_estate_climate_idx    REAL;  -- 国房景气指数最新值 (全国, 1995=100)
ALTER TABLE fact_macro_panel ADD COLUMN m1_yoy                     REAL;  -- M1 同比 (%, 全国)
ALTER TABLE fact_macro_panel ADD COLUMN m1_m2_scissors             REAL;  -- M1-M2 剪刀差 = m1_yoy - m2_yoy (百分点, 全国)
ALTER TABLE fact_macro_panel ADD COLUMN fai_yoy                    REAL;  -- 固定资产投资当月同比 (%, 全国)
