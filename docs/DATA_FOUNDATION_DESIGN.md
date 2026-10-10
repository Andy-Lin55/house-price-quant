# 京沪房价量化研究 — 数据底座设计文档 v1.0

> 目标：构建可长期迭代、支持归因拆解 + Alpha 因子挖掘的数据基础设施
> 原则：**Schema 先行、增量友好、可追溯、可重放**

---

## 一、整体架构

```
┌─────────────────────────────────────────────────────────┐
│                    数据底座 (Data Foundation)             │
├──────────────┬──────────────┬──────────────┬────────────┤
│  微观层       │  宏观层       │  辅助层       │  元数据层   │
│  (Listing/   │  (Macro      │  (POI/学区/   │ (快照血缘/  │
│   Transaction│   Panel)     │   租金/政策)  │  质量监控)  │
├──────────────┴──────────────┴──────────────┴────────────┤
│              存储: SQLite (dev) → DuckDB (分析)          │
│              调度: GitHub Actions (周度) / 手动           │
└─────────────────────────────────────────────────────────┘
```

---

## 二、核心 Schema 设计

### 2.1 微观层 —— `fact_listing_snapshot`（挂牌快照事实表）

> 核心思想：**每次快照全量落库，用 snapshot_date + hhid 做联合主键**，天然支持 Repeat-Sales 和调价分析

| 字段 | 类型 | 说明 | 因子用途 |
|---|---|---|---|
| snapshot_date | DATE | 快照日期 | 时序维度 |
| hhid | TEXT | 房源唯一ID | Repeat-Sales 主键 |
| city | TEXT | bj/sh | 城市分组 |
| district | TEXT | 区（朝阳/海淀...） | 地段固定效应 |
| bizcircle | TEXT | 板块（百子湾/望京...） | 更细地段 |
| community | TEXT | 小区名 | 小区指数 |
| total_price | REAL | 挂牌总价（万） | 核心价格 |
| unit_price | REAL | 挂牌单价（元/平） | 核心价格 |
| layout | TEXT | 户型（2室1厅） | Hedonic 特征 |
| area | REAL | 建筑面积（平） | Hedonic 特征 |
| orientation | TEXT | 朝向 | Hedonic 特征 |
| fitment | TEXT | 装修 | Hedonic 特征 |
| floor_info | TEXT | 楼层（中楼层/共18层） | Hedonic 特征 |
| build_year | INT | 建成年代 | 楼龄因子 |
| tax_status | TEXT | 满五唯一等 | 净得价调整 |
| **follow_count** | INT | 关注人数 | **情绪因子（独家）** |
| **days_on_market** | INT | 上架天数 | **流动性/情绪因子** |
| longitude | REAL | 经度（二期） | 地理因子 |
| latitude | REAL | 纬度（二期） | 地理因子 |
| crawl_ts | TIMESTAMP | 抓取时间戳 | 血缘追溯 |

**派生视图**：
- `v_price_change`：同一 hhid 相邻快照的价差/涨跌幅 → 调价动量因子
- `v_listing_turnover`：hhid 出现/消失 → 挂牌量/撤牌率因子
- `v_community_index`：小区月度 Repeat-Sales 价格指数

### 2.2 微观层 —— `fact_transaction`（成交事实表，二期）

| 字段 | 类型 | 说明 |
|---|---|---|
| hhid | TEXT | 关联挂牌表 |
| deal_price | REAL | 成交价（万） |
| deal_date | DATE | 成交日期 |
| list_price_orig | REAL | 原始挂牌价 |
| deal_cycle_days | INT | 成交周期（挂牌→成交天数） |
| price_adjust_count | INT | 调价次数 |

**核心派生**：`listing_deal_spread = (list_price - deal_price) / list_price` → 议价空间因子

### 2.3 宏观层 —— `fact_macro_panel`（宏观面板表）

| 字段 | 类型 | 频率 | 来源 |
|---|---|---|---|
| month | DATE | 月 | - |
| city | TEXT | - | - |
| nbs_price_index_mom | REAL | 月 | 统计局70城环比 |
| nbs_price_index_yoy | REAL | 月 | 统计局70城同比 |
| lpr_5y | REAL | 月 | 央行 |
| first_mortgage_rate | REAL | 月 | 融360/央行 |
| m2_yoy | REAL | 月 | 央行 |
| credit_impulse | REAL | 月 | 社融/GDP 计算 |
| land_premium_rate | REAL | 月 | 中指院/规自委 |
| population_inflow | REAL | 年 | 统计年鉴 |
| policy_event | TEXT | 事件 | 手工维护 |

### 2.4 辅助层 —— `dim_community`（小区维度表，二期）

学区 dummy、距地铁距离、物业费、容积率、绿化率、租金中位数

### 2.5 元数据层 —— `meta_snapshot_log`（快照血缘表）

| 字段 | 说明 |
|---|---|
| snapshot_date | 快照日期 |
| city | 城市 |
| row_count | 记录数 |
| new_hhid_count | 新增挂牌数 |
| removed_hhid_count | 撤牌数 |
| crawl_duration_sec | 耗时 |
| status | success/partial/failed |
| error_log | 异常信息 |

---

## 三、数据流设计

```
周度快照爬虫 (crawler/)
    ↓ 原始CSV → data/raw/{city}/{date}.csv
清洗+标准化 (crawler/normalize.py)
    ↓ 写入 fact_listing_snapshot
增量对比 (db/diff.py)
    ↓ 更新 meta_snapshot_log, 生成 new/removed 清单
质量监控 (db/qc.py)
    ↓ 异常告警（字段缺失率/价格异常值）
宏观数据同步 (crawler/macro_sync.py)
    ↓ 月度更新 fact_macro_panel
```

---

## 四、关键工程决策

| 决策点 | 选择 | 理由 |
|---|---|---|
| 存储引擎 | SQLite (dev) + DuckDB (分析) | 单文件易迁移，DuckDB 分析性能强 |
| 快照策略 | 全量快照而非增量 | 简单可靠，支持任意时间点回放 |
| 主键设计 | (snapshot_date, hhid) | 天然支持 Repeat-Sales 和存活分析 |
| 调度 | GitHub Actions 周度 + 本地手动 | 免费、可追溯 |
| 反爬 | 低频(周度)+UA轮换+随机延时 | 避免触发 captcha |
| 字段演进 | Schema 版本化 (ALTER TABLE) | 支持后续新增字段（如带看量） |

---

## 五、后续迭代路线（数据底座 → 因子）

- **v1.0（当前）**：挂牌快照 + 宏观面板 → 支持 Hedonic 归因 + 宏观敏感度 + 基础情绪因子
- **v1.1**：接入成交价 → 挂牌-成交价差因子
- **v1.2**：接入租金 → 价值因子
- **v1.3**：接入 POI/学区 → 地理/学区因子
- **v2.0**：DuckDB 分析层 + 因子库（factor_library 表） + 自动化 IC 报告
