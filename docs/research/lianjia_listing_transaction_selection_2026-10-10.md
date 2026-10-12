# 链家挂牌与成交价：GitHub 选型核验

核验日期：2026-10-10。范围仅限上海、北京链家/贝壳逐套挂牌与成交价。原工程 `/Users/360qf/Library/CloudStorage/OneDrive-Personal/投资/量化宏观/house_price_quant/` 及数据库均只读检查；未修改并行任务、未重复下载已有 CSV、未向链家发送新的采集请求。

## 结论

- 成交采集参考首选 **MinjieDING/Lianjia**：比本次其他成交候选有更多可检查的运行痕迹和公开数据。但仅有广州历史证据，不能称为已经稳定支持当前京沪；原样运行存在分页重复、漏页、缺少房源唯一标识等问题。
- 挂牌参考首选 **Jye10032/Lianjia-crawler**：可参考商圈拆分、会话、全局限速及统计设计。现有 housequant 已有持久化进度、页面状态及质量控制，应保留现有主框架，仅补所需模块。
- 本次没有找到可凭公开证据确认“当前京沪稳定取得挂牌及真实成交价”的即装即用 GitHub 项目。GitHub 代码不能证明本机极验封禁已经恢复。

## 现有数据审计

| 原工程目录 | CSV 文件 | 非空文件 | 原始行 | 不同 hhid/link | 同文件重复 ID 行 |
|---|---:|---:|---:|---:|---:|
| data/raw/bj/history | 37 | 36 | 1,852,778 | 292,098 | 320,418 |
| data/raw/sh/history | 6 | 4 | 2,610 | 2,208 | 106 |

这些是历史挂牌快照，不是成交数据，也不是当前在售套数。北京文件名日期覆盖 2022-09-23 至 2024-09-26；其中一个标记 2024-09-26 的文件时间戳对应 2026-05-04，日期需要核对，不能直接当成可靠快照日。上海非空文件名日期覆盖 2023-11-12 至 2024-06-15，只有浦东、静安、长宁。

北京重复 ID 行中发现 26 次报价与该文件首次出现报价不同。去重不能简单保留第一条；应保留原始行及冲突证据。跨日期同 ID 需保留，用于报价变化研究。

只读数据库核验：`transaction_observation` 为 **0 行**。大量现有挂牌文件不能填补真实成交标签缺口。

## 候选对比及证据边界

### 1. MinjieDING/Lianjia — 成交解析优先参考

- [仓库](https://github.com/MinjieDING/Lianjia)；核验版本 `53fb81814335d149bb9ac90055604fb05bc983cb`。
- [Notebook](https://github.com/MinjieDING/Lianjia/blob/53fb81814335d149bb9ac90055604fb05bc983cb/广州.ipynb)：Selenium、板块拆分、人工验证、断点保存。源码解析成交总价、单价、日期、挂牌价及周期。
- [进度文件](https://github.com/MinjieDING/Lianjia/blob/53fb81814335d149bb9ac90055604fb05bc983cb/checkpoint.json)记录 2025-11-05、71,020 条；这只是作者运行记录，未经全量去重或价格有效性核验。
- [公开数据](https://github.com/MinjieDING/Lianjia/blob/53fb81814335d149bb9ac90055604fb05bc983cb/partial_data.json)前 65,536 字节抽样发现 84 个总价字段，84 个均为数值；例如总价 597、436、233.8，单价 33325元/平、27924元/平，成交日期样本为 2025.09。链接为广州岑村板块。这证明文件含数字成交价字段，不是独立认证交易真实性，也不证明当前京沪可见。
- 重要缺陷：在 `for page in range(...)` 内预先访问及解析下一页后执行 `page += 1`，并不能推进迭代器；下一轮会再次处理同一页。Notebook 日志实际出现 pg19 重复解析。跨页面保留 Selenium 元素还会造成失效元素。下一页异常直接结束板块，可能漏页。记录只保存板块 URL，缺少逐套交易 URL/ID。价格为空或非数值时不做严格状态判定。
- [README](https://github.com/MinjieDING/Lianjia/blob/53fb81814335d149bb9ac90055604fb05bc983cb/README.md)报告账户封禁；其数量描述是作者经验，不是当前环境可保证的阈值。不能把换账号等建议当成稳定性方案。
- 无标准开源许可证声明，复用前需明确许可；现阶段作为结构和设计参考。

### 2. Jye10032/Lianjia-crawler — 挂牌参考

- [仓库](https://github.com/Jye10032/Lianjia-crawler)，GPL-3.0。
- [并行采集源码](https://github.com/Jye10032/Lianjia-crawler/blob/main/src/parallel_main.py)：商圈任务、线程会话、全局及区域限速、写入线程、运行统计。
- 2026-09 更新不能等同于京沪实测：近期提交主要为文档，功能代码更早。现有证据不能确认当前京沪抗封禁效果。
- [Issue 1](https://github.com/Jye10032/Lianjia-crawler/issues/1)作者建议区/子区拆分以提高覆盖；作者称特定分类页数受限，这不是所有城市永恒统一上限。
- 不提供实际成交价采集模块；“上次交易”日期不等于交易价格。

### 3. sonder-mei/Crawling-data-of-second-hand-housing-transactions — 贝壳备用解析参考

- [源码](https://github.com/sonder-mei/Crawling-data-of-second-hand-housing-transactions/blob/main/BeiKe_deal.py)：2025 年代码，requests + Cookie，解析贝壳成交列表总价、单价、成交日期。
- 默认绍兴，缺少京沪实测及公开成交数据证明；缺价写“暂无数据”，三次失败跳页，不适合直接承担完整覆盖任务。
- 无标准许可证声明。本次成交证据弱于 MinjieDING。

### 4. linpingta/lianjia-eroom-analysis — 已有历史数据来源

- [仓库](https://github.com/linpingta/lianjia-eroom-analysis)：原工程已保存北京 37、上海 6 个 CSV。保留现有资产，跳过再次下载。
- 历史挂牌用途，不能当当前实时渠道或真实成交标签。

### 5. 本次增补筛查后排除

- [URS1023/LianJia](https://github.com/URS1023/LianJia)：主功能为租房；`3.py` 成交路径仍含 `requests.urlopen`、`unicode` 和旧 HTML 选择器，不能依据近期仓库日期判定成交模块可用。
- [helloworld0118-dev/crawler](https://github.com/helloworld0118-dev/crawler)：README 明确没有使用成交爬虫。
- [JeasonLi2024/Python_Spider_Project](https://github.com/JeasonLi2024/Python_Spider_Project)：主采集源是房天下，非本次链家范围。
- [georgelue0321-vibe/chm_34cities_monitor](https://github.com/georgelue0321-vibe/chm_34cities_monitor)：聚合监测用途，非逐套链家价格明细。
- 2016—2021 年旧链家成交脚本及空仓库，缺少当前可用性证据，不列为开发主线。

## 最小开发路线与验收

1. **成交可见性先验证**：在用户可正常访问的会话内，京沪各选少量已知成交页面，核对总价、单价、面积、成交日期和逐套 URL/ID。记录可见、未披露、区间、遮挡、登录、验证、解析变化等状态。当前封禁期间不继续重试。
2. **先接成交解析再扩量**：参考 MinjieDING 字段和 DOM，接入现有本地 housequant 的页面状态、不可变证据及数据库机制。只取本来可见的价格；没有披露的价格保持为空。交易日期、发布日、采集日分别存储。成交表与挂牌表分开；不得把下架直接判为成交。
3. **逐页提交并可恢复**：每页只访问和解析一次；页面内容、记录及进度原子提交。遇验证/封禁暂停，不能将失败页计为完成或换板块跳过。优先平台交易 ID；否则保留逐套来源 URL 作为源记录标识，明确去重依据。
4. **挂牌只补新缺口**：原有历史文件按内容哈希和导入清单避免重复；当前挂牌按商圈/价格面积条件拆分并记录覆盖。跨日期保留快照；同次采集重复去重，有报价冲突保留证据。近期增量及上海覆盖不足区域优先。
5. **稳定性与效率验收**：京沪挂牌、成交分别测试连续分页、暂停恢复、重复率、价格有效率、未完成页数量；至少跨 3 天复核会话恢复及人工介入次数。设置预先约定的页数与覆盖目标，实际报告完成比例、有效新增记录/小时和介入频率。样本成功不能表述为全市稳定取数。

如果京沪正常登录后仍不披露真实成交价，解析库无法补出字段；当时应明确记录来源不可用，另外评估授权逐套成交数据，而非用挂牌、下架或估计数值替代真实成交。
