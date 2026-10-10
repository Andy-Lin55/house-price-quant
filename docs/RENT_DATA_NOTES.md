# 链家租房数据爬虫 — 结构、切片策略与风控实测笔记

> 最后更新：2026-10-10（含租房频道匿名访问边界的完整实测结论）
> 用途：租金回报率价值因子（rental_yield = 年租金 / 挂牌总价，房产版 EP）

---

## 一、租房列表页结构（实测）

链家租房列表页（`{city}.lianjia.com/zufang/`）与二手房列表页是**完全不同的两套模板**，
不能复用 `lianjia_snapshot.py` 的正则。结构要点：

| 字段 | 位置 | 实测样例 |
|---|---|---|
| hhid | `<div class="content__list--item" data-house_code="BJ...">` | `BJ2212781773102776320`（普通房源）/ `1018045`（公寓类） |
| 标题 | `<p class="content__list--item--title">` | `整租·首开铂郡8号院 4室1厅 南`（前缀=整租/合租/独栋） |
| 区-板块-小区 | `<p class="content__list--item--des">` 内三个 `<a>` | `朝阳区-三里屯-首开铂郡8号院` |
| 面积 | des 内 `270.55㎡` | 浮点 |
| 朝向 | des 内 面积与户型之间 | `南` / `南 北` / `东 南 北` |
| 户型 | des 内 | `4室1厅3卫`（比二手房多"卫"维度） |
| 楼层 | des 内 `<span class="hide">` | `中楼层 （18层）` |
| 月租金 | `<span class="content__list--item-price"><em>30000</em> 元/月` | 整数；**公寓类为区间** `3143-3174`（取中点入库） |

解析实现：`crawler/lianjia_rent.py` 的 `parse_rent_page()`。

**解析成功率（2026-10-10 北京首页实测，n=30）**：
- rent_price 100%（30/30），area 100%，layout 96.7%，orientation 100%
- bizcircle 86.7%（缺失 4 条全部是"独栋·xx公寓"类房源——公寓按门店组织，des 中无"区-板块-小区"链接，固有缺失）
- 上海首页 bizcircle 解析率更低（66.7%），同因：公寓类房源占比更高

---

## 二、风控实测（关键结论，推翻任务书假设）

### 2.1 实测矩阵（2026-10-10，裸 HTTP + Playwright 思路验证）

| URL 形态 | 匿名结果 | 说明 |
|---|---|---|
| `/zufang/`（裸首页） | **HTTP 200，30 条** | 每城稳定基线 |
| `/zufang/pg1/` | 302 → **clogin**（登录页） | 连显式 pg1 都被拦 |
| `/zufang/pg2/` | 302 → clogin | 翻页全拦 |
| `/zufang/rp3/`（价格筛选） | 302 → clogin | 筛选页全拦 |
| `/zufang/l1/`（户型筛选） | 302 → clogin | 同上 |
| `/zufang/{板块slug}/` | 302 → clogin | 板块页全拦 |
| `/zufang/c{小区id}/` | 302 → clogin | 小区在租页全拦 |
| `/ditiezufang/li651/`（地铁） | 302 → clogin | 地铁筛选全拦 |

**以上结论不受以下因素影响**（均已实测无效）：
- 带首页返回的 `lianjia_uuid/lianjia_ssid/select_city` Cookie
- 带 `Referer: /zufang/` 头
- 切换桌面/移动端 UA
- 请求间隔拉长（8s+）

### 2.2 与挂牌爬虫风控的本质区别

| | 二手房挂牌 | 租房 |
|---|---|---|
| pg1 | 200 | 只有**裸首页** 200，显式 `pg1` 都 302 |
| pg2+ | 302 → **captcha** | 302 → **登录页** |
| 筛选页 | 未测（挂牌爬虫用翻页） | 302 → 登录页 |
| 风控层级 | WAF IP/会话门禁 | **登录门禁**（更严格） |

> ⚠️ **租房频道的匿名访问边界比二手房更严**：二手房至少 pg1 显式 URL 可抓，
> 租房连板块筛选/翻页的匿名门都没有。**"分板块×分价位×分户型切片"策略在匿名态下不可行**——
> 这不是 captcha 问题（打码平台无解），而是登录门禁。

### 2.3 因此本期的务实策略

1. **基线必抓**：每城裸首页 `/zufang/`，30 条/城/天，覆盖 19-24 个板块。
2. **切片机制完整实现**：`build_slices()` 生成 板块×价位×户型 笛卡尔积（北京 65 slug × 8 价位 × 4 户型 = 2080 切片），每个切片如实抓第 1 页，302 记入 `meta_rent_slice_log`（`blocked=1, block_target='login'`），不静默失败。
3. **登录态扩展口**：`--cookies-file` 注入 Netscape 格式 Cookie。拿到登录态后切片策略立即生效，理论覆盖量 = 切片数 × 30 条。

---

## 三、覆盖量估算

### 匿名态（当前）
- 北京：30 条/天（24 板块），上海：30 条/天（19 板块）
- **累计价值**：按 Repeat-Sales 思路，每日快照积累后，同一 hhid 的租金变动、
  板块租金中位数的时间序列都可计算。30 条/天 × 30 天 ≈ 900 条/城/月，
  其中相当一部分是持续在租房源（链家租房挂牌周期通常 1-4 周），月度去重后估算 300-500 独立房源/城。

### 登录态（二期，拿到 Cookie 后）
- 北京：2080 切片 × 30 条 = 理论上限 62400，实际受房源总量限制
  （链家北京在租约 7.2 万套，见首页 `data-total="72017"`）
- 每切片第 1 页 30 条，热门板块×价位×户型组合大多有 30 条，冷门组合可能 0-10 条。
  保守估计有效切片 30% × 平均 20 条 ≈ **1.2 万条/城**，去重后约 8000-10000 独立房源。

---

## 四、文件与用法

### 4.1 交付文件
- `crawler/lianjia_rent.py` — 租房爬虫（切片生成/抓取/解析/落盘）
- `crawler/normalize_rent.py` — 清洗入库 `fact_rent_snapshot` + 板块中位数汇总
- `crawler/test_rent.py` — 冒烟测试（真实抓北京首页，断言解析正确性）
- `db/rent_init.sql` — 建表（`fact_rent_snapshot` / `meta_rent_slice_log` / `v_rent_by_bizcircle` / `v_rental_yield`）

### 4.2 用法
```bash
# 冒烟测试（真实抓北京首页，断言 price/layout/area）
uv run python crawler/test_rent.py

# 北京：基线首页 + 12 个筛选切片（筛选切片当前全被拦，但如实记录）
uv run python crawler/lianjia_rent.py --city bj --max-slices 12

# 上海：只抓基线首页（日常快照推荐，最快且不被风控打扰）
uv run python crawler/lianjia_rent.py --city sh --baseline-only

# 清洗入库 + 板块中位数汇总
uv run python crawler/normalize_rent.py --city bj
uv run python crawler/normalize_rent.py --city sh

# 二期：拿到登录态后跑全量切片
uv run python crawler/lianjia_rent.py --city bj --cookies-file cookies.txt
```

### 4.3 输出
- `data/raw/{city}/rent_{date}.csv` — 原始快照
- `data/raw/{city}/rent_{date}.slices.csv` — 切片抓取日志（含 302 记录）
- `data/raw/{city}/rent_by_bizcircle_{date}.csv` — 板块租金中位数汇总
- DB：`fact_rent_snapshot`（明细）、`meta_rent_slice_log`（切片血缘）、
  `v_rent_by_bizcircle`（板块中位数视图）、`v_rental_yield`（租金回报率联算视图）

---

## 五、租金回报率联算（已验证可行）

`v_rental_yield` 视图把同一 (city, bizcircle, snapshot_date) 的租金中位数与挂牌总价中位数联算：

```
rental_yield_pct = 月租金中位数 × 12 / (挂牌总价中位数_万 × 10000) × 100
```

**2026-10-10 实测**（每侧仅 30 条样本，板块重叠 3 个）：

| 板块 | 月租金中位数 | 挂牌总价中位数 | 租金回报率 |
|---|---|---|---|
| 亦庄河西区 | 5,565 元 | 278 万 | 2.40% |
| 北七家 | 5,000 元 | 116 万 | 5.17%（n=1 噪音） |
| 后沙峪 | 4,300 元 | 508 万 | 1.02% |

数量级符合常识（京沪住宅租金回报率普遍 1-2.5%）。**链路已通，瓶颈在板块重叠样本量**：
- 短期：每日快照积累 + 板块重叠自然增长
- 中期：登录态解锁切片 → 租金侧板块覆盖从 24 → 100+，重叠板块大幅增加
- 挂牌侧也需要扩大板块覆盖（当前挂牌也只有 pg1 的 30 条）

---

## 六、下一步（二期）

1. **登录态 Cookie 注入**（最高优先级）：手动登录链家 → 导出 Netscape Cookie →
   `--cookies-file` 重测切片。若放行，北京覆盖量从 30 → 8000+。
2. **挂牌侧同步扩板块**：租金回报率需要两侧同板块数据，挂牌爬虫也需要切片化。
3. **每日定时快照**：租金挂牌更新快，每日基线快照的 Repeat-Sales 价值高于单次大量抓取。
4. 公寓类房源的 bizcircle 补全：可用小区详情页（二期）或经纬度反查。
