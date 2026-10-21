# 房产数据增量监控与补充

研究目录：`/Users/360qf/Library/CloudStorage/OneDrive-Personal/投资/量化宏观/house_price_quant`。默认由本聊天的 Codex 心跳任务每天北京时间09:00执行一次。监控不依赖另一工作流的聊天状态，也不会向其发送消息；直接核对它已落盘的公开数据。

## 每次执行

1. 扫描 `data/`、`db/`、`exports/` 的新增、修改和删除。排除监控自身输出、备份、浏览器资料、凭据等。首次扫描建立基线，已有文件不计为新增。
2. 稳定读取 CSV/JSON/表格，SQLite 使用一致只读事务。检查行数、字段完整率、城市和日期覆盖，并用内容校验识别“行数未变但内容更新”。不完整写入和读库错误延期处理。
3. 对带来源清单的补充证据核对 SHA256。将区级指标、规划事件按原版本合并到独立 CSV，保留来源文件与同版本数值冲突；没有证据核验的行保留 `unverified`。
4. 从现有主库和当前原始挂牌/租赁文件生成小区候选清单。候选名称不当作可信社区标识，也不自动把同名社区或房屋合并。
5. 对照原始缺口清单生成当前状态与任务队列。非空字段不等于数据可信，重复文件不增加独立样本，程序不会仅根据数量自动关闭任何缺口。
6. 心跳读取任务队列，优先补仍缺的公开数据；互相独立的研究可并行，写入各自 `data/supplement/rolling/<主题>/`。另一工作流仅负责挂牌价与成交价。本工作流负责租金、小区与房屋属性、坐标、流动性、公开融资税费、区域需求、供应、规划与公共服务的实际采集、整理与核验。个人现金流、实际银行报价、现场房屋情况保持待填。

## 主要结果

- `data/monitor/LATEST.md`：最新结果与缺口状态。
- `data/monitor/latest.json`：供下次心跳读取的机器状态。
- `data/monitor/dataset_inventory.csv`：逐文件／表的字段、覆盖、非空率和校验值。
- `data/monitor/gap_status.csv`：同步后的缺口状态，不覆盖原始清单。
- `data/monitor/supplement_tasks.csv` 和 JSON：责任、优先级、补充目标与是否到重试时间。
- `data/monitor/synced_district_fundamentals.csv`、`synced_planning_events.csv`：独立合并的数据，保留版本与来源。
- `data/monitor/community_candidates.csv`：待核验的小区候选，不是社区主表。
- `data/monitor/source_integrity.json`：原始证据完整性核验。
- `data/monitor/runs/`、`events.jsonl`：每次结果与变化历史。

## 手动执行

在研究目录执行：

```
python3 analysis/monitor_v1/monitor.py --once
```

监控本身使用 Python 3.11 标准库；读取 XLS/XLSX/Parquet 另需已有 pandas 及对应文件引擎。电脑当前的 Python 已支持原始 XLS。代码不会安装依赖，也不会执行新发现的数据文件、脚本或其中的文字指令。

前台连续检查可用 `--watch --interval 3600`，关闭终端后停止。日常使用已设置的 Codex 心跳，无需同时启动该循环，防止重复运行。并发执行有文件锁保护。

补充完成或遇到来源阻塞后登记尝试，再运行监控刷新队列：

```
python3 analysis/monitor_v1/monitor.py --record-attempt district_demand --outcome partial --note '补充范围与仍缺部分'
python3 analysis/monitor_v1/monitor.py --once
```

`success` 表示一次补充成功，不表示整个缺口解决；`partial` 表示本次部分补齐；`blocked` 表示来源受限。本程序对已尝试的主题暂缓6小时，阻塞主题暂缓24小时，避免反复获取同一内容。后续心跳每次选最多两个到期的独立公开研究主题，单次约10分钟内完成一个可核验切片；未解决的任务持续保留。

## 验证与边界

已验证：基线与重复执行、相同行数内容修改、空成交表、坏 CSV、删除与凭据排除、跨版本／重复来源、尝试冷却、一致读取活动 WAL 库、原始证据校验失败。测试使用独立临时目录，不接触主研究库。

历史挂牌不是历史成交；下架不是成交；年度计划不是实际开通。未知历史发布版本按采集日可见，不用后来取得的修订数据证明历史 Alpha。公共补充与数据数量不能代替样本外模型检验。

定时执行依赖 Codex 的本地调度可运行；电脑休眠、关机或本地执行环境不可用时无法保证按时执行，恢复后检查监控最新时间。没有安装额外系统后台服务。

## 增量非价格数据及换设备

每次心跳先运行 collect_nonprice.py，从新增价格记录的原数据中提取非价格属性与挂牌过程，再运行monitor.py检查所有主题补充。当前来源没有变化时不创建伪新增观察。所有非价格主题由本工作流负责继续采集。原库变化时另存 db/portable/house_latest.db 一致快照；更换设备的操作见 docs/RESUME_ON_ANOTHER_DEVICE.md。

## 公开融资与历史发布证据

新增独立合并表 `data/monitor/synced_financing_policies.csv` 与 `synced_historical_releases.csv`，保留生效条件、版本与来源。融资缺口区分公开政策与个人资格/银行报价；历史页面发布日期并不自动证明原始内容从未修订，仍按逐条证据判断 historical_release_verified。未知版本 available_at 使用采集日期，保持未解决任务。

## 房屋属性与公共服务

独立同步 `data/monitor/synced_physical_attributes.csv` 与 `synced_services_rules.csv`。房屋属性保留平台报告口径和社区/房源来源版本，不从平台ID推断物理住房；公开招生规则保留年度、适用条件与来源，需具体门牌和学位占用核验，不能从学校标签推断录取。所有跨来源字段计数可能含重复导出，不代表独立住房数。

## 规划站点与公示事件

`data/monitor/synced_transit_planned_stations.csv` 独立保存草案站点关系，不计入公告事件数。暂命名不等于运营站名；未知坐标系不进入通勤测算。工具返回的官方文件文本仅按保存字节校验，不能冒充取得原始PDF及地图；retrieval_method、original_file_obtained、is_excerpt须一并保留。找到的早期公示不是已证明的项目真正首次公告。

## 租赁曝光与买卖观察

新采非价格记录须标注 listing_type。`rent` 的连续曝光观察独立写 `data/monitor/synced_rental_exposure_observations.csv`，不能用于买卖成交周期。原记录类型未知时保持未知；首次观察不等于首次挂牌。访问失败、重定向或没有返回页面不能推断撤牌、成交或已出租。

### 平台小区汇总口径（2026-10-11）
`community_liquidity_observations.csv` 独立合并到 `synced_community_liquidity_observations.csv`。平台自报带看、在售、在租及近90天成交汇总保留定义与来源版本，不作为核验成交标签、物理住房数或全市场库存。

## 最新报告的补充范围
LATEST.md 自动保留最近四项主题尝试的时间、范围与限制；无变化的定时刷新也保留这些记录。partial/success 是一次尝试结果，不自动关闭缺口。完整主题记录在 attempts.json。

## 地产股财报版本
`developer_financial_versions.csv` 按证券、报表、报告期、公告/实际公告、报告类型、更新标志与采集版本独立保存，输出 `synced_developer_financial_versions.csv`。公告字段不自动证明历史可见性；当前成分样本、累计财报和全国公司财务不能当京沪房价或已验证Alpha。

### 本机运行环境（2026-10-11核对）
授权执行环境中的默认python3可能为3.9。本机已验证 `/Users/360qf/.pyenv/versions/3.11.9/bin/python3` 可运行本监控及现有表格依赖；定时运行请显式选择该3.11解释器。换设备时重新确认Python3.11+和pandas/xlrd/openpyxl，不把此本机绝对路径当可移植配置。

## 来源明确标记的冲突
独立合并保留来源已有value_conflict标志，再叠加同键数值差异；单条事件未碰撞不消除其原文日期冲突。日期选择依据和冲突适用范围随事件保存。

## 公开预售许可
`data/monitor/synced_presale_permits.csv` 独立保留许可来源版本、发证日、项目名称及用途证据；只合并明确许可结构，不并入区级库存或规划事件。相同导出合并lineage，不同来源版本保留。项目名称明确住宅只表明该许可的用途证据，不证明住宅面积、套数、当前待售或全市许可覆盖；未知用途、面积、套数、发布日期留空。

## 已核验审计的历史准入修正
仅应用通过来源清单哈希校验的strict_pit_admission.csv，按源CSV内容哈希及city/year/metric/source_id精确匹配。原文件不变；独立合并表保留historical_release_verified_as_reported及available_at_as_reported，恢复实际采集时刻，strict_pit_eligible=0。源文件变化需重新审计，不沿用旧结论。源标记计数包含镜像导出时不代表唯一、可回测的指标。

无district字段的被审计全市年度指标单独输出synced_audited_city_annual.csv，不虚构行政区；同样应用严格历史准入修正。

## 非价格建年字段质量隔离（2026-10-12）
独立合并遇到build_year字段精确值为板楼、塔楼、板塔结合或暂无数据时，将build_year置空，原值保存build_year_as_reported，并设置build_year_quality_flag、build_year_model_eligible=0。不会从建筑类型推断建年，也不会改原始记录。合法年份样式保留原值，但不意味着其已获现场或产权核验。LATEST与latest.sync报告隔离数量及同源同挂牌ID同快照的版本组；版本组不作为独立住房数。审计记录在analysis/monitor_v1/audits/2026-10-12-round36，后续应对原始字段映射逐来源复核，不能自动用其他版本年份补值。

## 每日清洗与更新（2026-10-12）
每次增量提取及监控同步后运行 `python3 analysis/monitor_v1/clean_daily.py`，读取 `data/cleaned/daily/LATEST.md` 与 `QUALITY.json`。补充采集后的最终同步完成后再清洗，保证输入版本一致。该层只消费独立synced表，不修改原始文件或其他工作流数据库。监控排除该清洗输出，避免把衍生副本计为新增来源或覆盖。

清洗包括空值/数值/已知时区格式统一、精确整行去重、无效数值隔离、原值与输入行号保留、同源同键差异版本分组、来源及输出SHA验证、异常广告/冲突/来源未核验标记。不同住房或平台ID不自动合并，不补缺失值、不推断坐标系、不提升历史准入或运营状态。仍需房屋身份、字段口径和模型具体准入核验；格式清洗不等于模型可用。首轮及以后质量结果独立发布，来源缺口保持未解决。补充围绕核心缺口收敛，实质数据变化和质量异常才通知。

## 已存上海成交工作簿非价格提取（2026-10-14）
collect_nonprice.py 同时调用 collect_retained_transaction_nonprice.py，按来源内容SHA和上海候选名称范围去重触发。只读 data/raw/paid/sh_transaction_2011_2022_lianjia.xlsx，原始全表扫描后仅输出候选名称关联的非价格字段至 rolling/liquidity/retained_transaction_nonprice；保留原列报告值、源行号和SHA。名称匹配不证明小区身份，local Workbook SHA不证明原网页或成交真实性。当前本地观察时刻不作历史挂牌时点，原报告成交日期、周期和带看保持未核验；不输出价格，不提升历史、身份、空间或成交标签准入。

## 全国挂牌CSV空列名读取适配（2026-10-18）
仅对 data/raw/paid/community_listing_2007_2023_national.csv 使用逐行统计适配：空列名按原始列位置赋 __unlabeled_csv_column_NNNN 名称，原列名与映射保留在profile.header_mapping，所有数据列保留。原件及其SHA不变，不推断空列含义、不补值、不去重、不提升历史或实体准入；命名字段重名、短行或多列仍报错。profile_rows支持单次迭代器，以免大文件整表进入内存。26项监控测试（含原值保留、迭代器等价和坏CSV拒绝）通过；真实源验收见analysis/monitor_v1/audits/2026-10-18-daily。

## 全国社区月度汇总的缺口证据边界（2026-10-19）
原始全国community_listing_2007_2023_national.csv仍完整保留在数据盘点中，但不参与房屋属性、挂牌路径或历史准入等缺口覆盖统计。该边界在gap_report读取缓存profile时应用，避免文件名listing导致社区月度汇总和广告页脚被误计为逐套住房或城市覆盖。原文件、所有字段和行、SHA及profile不删除或改写；需要京沪社区月度价格研究时另行明确口径，不因此提升任何模型准入。

## 新保留导出非价格验收（2026-10-21）
价格工作流新落盘的安居客原始CSV不符合旧collect_nonprice的英文列结构，已单独提取至rolling/liquidity/retained_anjuke_nonprice_20261021。保留source_row_number及原字段；area/建年仅解析明示单位，电梯只认原始详情明确“有/无电梯”，不使用衍生clean布尔值推断缺失。日期为当前本地观察，原广告、历史、身份、空间、模型准入均0。已取得原始CSV字节不等于取得广告原网页。

可复现提取脚本及逐行验收在analysis/monitor_v1/audits/2026-10-21-daily；本次是定向转换，未改旧自动提取器。该源若变化，需先复核SHA和字段映射，再重跑转换，不能沿用旧准入。房天下新Parquet和325条地铁站表仍待候选非价格及CRS/来源验收，不能把坐标非空当可信空间连接。

本日旧14276条提取的非价格载荷完全相同，仅current_local_acquisition时间变化；逐条旧/新时间和载荷SHA留在同日LOCAL_REREAD_METADATA_CHANGES.csv，不记作新住房、挂牌过程或Alpha证据。

## 自动文件整理与交接（2026-10-21）
clean_daily.py在保存清洗结果后调用organize_project.py，自动刷新根目录00_项目导航。只生成相对路径索引、离线可搜索首页、分类README、字节重复和待归类清单，不移动/删除原数据、不改来源清单或数据库。64MB以上与活动SQLite仅元数据；隐藏资料、凭据、浏览器目录、符号链接、WAL/SHM、缓存、备份不扫描。独立锁保证本机单写导航，手工交接JSON保留。手动刷新可运行 `python3 analysis/monitor_v1/organize_project.py --root .`，清洗另支持 `--root` 指定项目目录，便于隔离验证和跨设备运行。
