# 京沪土地招拍挂数据源笔记（土地溢价率供给预期因子）

> 探查日期：2026-10-10（全部实测，HTTP 200，真实抓取验证）
> 爬虫：`crawler/land_auction.py`；入库：`crawler/normalize_land.py` → `fact_land_auction`

## 1. 数据源与 URL 规律

### 北京 —— 市规自委「土地成交一览表」（无反爬，requests 直连）

- 页面：https://yewu.ghzrzyw.beijing.gov.cn/gwxxfb/tdsc/tdcjylb.html （layui 前端，数据走 JSON 接口）
- **列表接口**（GET，返回 JSON，含全部关键字段）：

  ```
  https://yewu.ghzrzyw.beijing.gov.cn/zkdncms/tdgltdsc/tdcjylb/esSearchList?page={N}&limit={M}[&year={YYYY}][&landid=..][&jingDeRen=..]
  ```

  返回 `{code:"0", count: 2057, data:[...]}`，**列表自带**：`landid`(交易编号)、`title`(宗地名称)、
  `landlocation`(宗地位置)、`county`(区划代码)、`landusetype2`(用地性质)、`landtotalarea`(土地面积㎡)、
  `maxarea`(规划建筑面积上限㎡)、`startprice`(起始价万元)、`chengJiaoJinE`(成交金额万元)、
  `chegnJiaoShiJian`(成交时间，注意字段名是 typo "chegn")、`jingDeRen`(竞得人)、
  `announcetype`(102=挂牌/101=招标/103=投标)、`issuccessDictText`(已成交)。
- 详情接口：`/zkdncms/tdgltdsc/esSearchDetail/{id}`（列表字段已足够，爬虫未使用）
- 编码 UTF-8 JSON；无登录、无验证码、无频率限制迹象（仍按 2-3s 保守延时）。
- `count` 返回总量（2026-10 实测 2057 条），`year` 参数可按年过滤（如 2024 年 85 条）。

### 上海 —— 上海土地市场「交易结果」（瑞数动态反爬，必须 Playwright）

- 入口：https://biz.ghzyj.sh.gov.cn/shtdsc/wz/ → 土地交易 → iframe `https://biz.ghzyj.sh.gov.cn/shtdsc/jy/view/web/transaction/index.html`
- **瑞数信息动态令牌**（`/4QbVtADbnLVIc/d.FxJzG50F....js` + 混淆 meta）：curl/requests 拿到的只是反爬壳，
  必须先用 Playwright 加载首页让 JS 种下动态 cookie，然后**在页面上下文里 `fetch` 同源接口**（本项目方案，稳定）。
  备用方案：直接 `page.goto` 详情 URL 也可行（实测）。
- 接口（全部相对 `/shtdsc/jy/`）：
  1. **交易结果列表** `POST api/result/list`，表单：`page, limit, busType=出让地块`
     （还可选 `resultStartTime/resultEndTime/blockName/blockNoticeNo/resultName`）。
     返回 HTML 片段：地块名称、公告号、竞得人、成交价格(万元)、竞得日期 + `jumpR(resultId)`。
     `limit` 上限实测 ≥2000（一次拉 2000 条成功，覆盖 2020-01 至今）。
     **列表无起始价**。
  2. **结果详情** `GET api/result/info/{resultId}`：所属区域、土地用途（"子地块:用途;..."格式）、
     出让面积、容积率、出让年限、竞得价、竞得人、竞得日期。**已成交地块此页无起始价**。
  3. **地块信息检索** `POST api/wz/blockInfo/list`，表单：`busType=出让地块&blockNoticeNo={公告号}`
     → 得 `jumpB(appId)`。用公告号反查同一地块（appId 与 resultId 相同，但**直接 GET
     `api/wz/blockInfo/info/{resultId}` 不带 XHR 头会被瑞数降级返回空壳**）。
  4. **地块信息详情** `GET api/wz/blockInfo/info/{appId}`（**须带 `X-Requested-With: XMLHttpRequest`**）：
     含 **起始价（万元）**、当前交易状态、竞买申请人数、未竞得人等。
- 上海起始价链路：`result/list → result/info（无起始价）→ blockInfo/list?公告号 → blockInfo/info（有起始价）`。
  每块地 2-3 次请求，实测 2020 年至今地块起始价命中率 ~80%+（部分老地块/特殊公告查不到，如实留空）。

## 2. 字段可提取性对照

| 字段 | 北京 | 上海 |
|---|---|---|
| land_id | ✅ `landid` 交易编号（如 京土储挂（昌）[2024]050号） | ✅ 公告号（如 2026069HB），加 `SH-` 前缀 |
| district | ✅ county 区划代码映射（110120=经开区） | ✅ 详情"所属区域/所属区县" |
| location | ✅ title/landlocation | ✅ 地块名称 |
| deal_date | ✅ chegnJiaoShiJian | ✅ 竞得日期 |
| start_price | ✅ startprice（万元） | ✅ blockInfo/info 起始价（命中率约 80%） |
| deal_price | ✅ chengJiaoJinE（万元） | ✅ 列表成交价格（万元） |
| buyer | ✅ jingDeRen | ✅ 竞得人（联合竞买用 "+" 连接） |
| usage | ✅ landusetype2（如 R2二类居住用地） | ✅ 土地用途（普通商品房/科研设计用地...） |
| building_area | ✅ maxarea（规划建筑面积上限㎡） | ⚠️ 无直接值，按 出让面积×平均容积率 **估算**（usage 中标注） |
| floor_price | 计算：deal_price×10⁴/maxarea | 计算：deal_price×10⁴/估算建面（精度低于北京） |
| 土地面积 | ✅ landtotalarea | ✅ 出让面积（未入库，在详情里） |

## 3. 覆盖时间与更新频率

- **北京**：接口全部 2057 条（2026-10 实测），最早记录可追溯至 2021 年前后（更早数据走旧系统，本站不含）。
  新成交地块成交后 1-3 个工作日内公示。
- **上海**：limit=2000 单页实测拉到 **2020-01-10 ~ 2026-09-30** 共 2000 条，实际总量略多于 2000
  （翻页可补齐；2020 年之前的在旧"上海土地市场网"，已下线/迁移）。
  成交当日或次日公示。
- 两站均为官方第一发布渠道，适合月度增量更新（北京可用 `year` 参数只拉当年）。

## 4. 溢价率与楼面价计算

```
premium_rate (%) = (deal_price - start_price) / start_price × 100
floor_price (元/㎡) = deal_price(万元) × 10000 / building_area(㎡)
```

- 挂牌出让**底价成交溢价率=0 是常态**（尤其工业/商服），溢价集中出现在热门住宅地块。
- 北京 2024 样本示例：昌平 R2 居住用地 起始 210770 万 → 成交 211430 万，溢价 0.31%；
  2026-09 顺义后沙峪住宅 起始 70.71 亿 → 成交 82.99 亿，溢价 **17.37%**。
- 上海 2026-09 闵行古美北宅地 起始 51.56 亿 → 成交 64.16 亿，溢价 **24.44%**（多家联合体竞拍）。
- 上海 building_area 为估算值，分析楼面价差时建议用"成交价/出让面积"（地面价）交叉验证，
  或只横向比较同容积率地块。

## 5. 两城结构差异（工程要点）

| | 北京 | 上海 |
|---|---|---|
| 反爬 | 无 | 瑞数动态令牌（必须真实浏览器上下文） |
| 技术栈 | layui + JSON ES 接口 | Spring MVC 返回 HTML 片段（服务端模板） |
| 单请求字段密度 | 高（列表即全字段） | 低（每块地 2-3 次请求拼齐起始价） |
| 翻页 | page/limit + count 总量 | page/limit，limit 可到 2000，无总量字段（拉到空页为止） |
| 规划建面 | 直接给出（maxarea） | 需 面积×容积率 估算 |
| 抓取速度 | 42 页×50 条 ≈ 2 分钟 | 列表 1-4 页 + 每地 2 次详情请求 ≈ 2000 地 × ~3s ≈ 1.5-2 小时 |

## 6. 已知失败/边界情况（如实记录）

- 上海部分记录起始价缺失（约 15-20%）：原因包括 ①老地块（2020-2021）blockInfo 检索不到公告号；
  ②"先租后让/标准地/集体土地"等非"出让地块" busType 的记录走别的 tab，本爬虫只抓"出让地块"。
- 上海公告号 `2026069HB/ha/hb` 同一场组合出让拆成多条成交记录，溢价率按各条自身起始价计算；
  组合地块（HB）与子地块（ha/hb）会重复出现同一场交易的不同口径，分析时按 land_id 去重或只取组合记录。
- 北京 `issuccess=已成交` 之外还有"流拍/中止"记录混在列表（`chengJiaoJinE` 为空），入库时成交价为空即视为未成交，不参与溢价率统计。
- 北京亦庄经开区 county=110120 非法定行政区，映射为"北京经济技术开发区"。
- 上海楼面价因建面为估算，**绝对值谨慎使用**；溢价率（核心因子）不受影响。

## 7. 复现命令

```bash
# 北京全量（requests，无需浏览器）
python3 crawler/land_auction.py --city bj --max-pages 999

# 上海全量（playwright 过瑞数；--no-detail 可只拉列表快速看量价）
uv run --with playwright --with requests python crawler/land_auction.py --city sh --max-pages 4

# 冒烟测试（真实抓取）
python3 crawler/test_land.py                                  # 北京
uv run --with playwright --with requests python crawler/test_land.py --sh   # 含上海

# 入库
python3 crawler/normalize_land.py
```
