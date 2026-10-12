# 本地房价研究工具 v0.2

用途：在本机保存链家公开挂牌和租赁观察，供 Codex 查询及批量导出。北京、上海共用采集器。研究数据保存在统一 OneDrive 工作目录，运行环境和登录会话按设备管理。

## 已实现

- 房源与页进度同时保存；中断后以明确的任务编号恢复，不会把“记录过进度”误认为“数据已保存”。
- 每次观察保留历史；挂牌总价单位万元，月租单位元；区间租金保留上下界。
- 持久浏览器会话与独占锁；遇到登录、人机验证、页面变化立即暂停并保留已完成数据。
- 只读 MCP 查询、历史查询、质量检查、同范围比较、宏观/土地/地产股补充数据查询。
- CSV/JSONL 批量导出，核对行数并附来源、单位、范围和质量清单。
- 原始数据库保留。旧数据覆盖范围标为未知；旧租售收益率和挂牌周转视图停用，避免不可靠统计进入研究。

## 使用

本地部署目录为 `/Users/360qf/Library/CloudStorage/OneDrive-Personal/投资/量化宏观/house_price_quant`。以下操作在该目录进行：

```sh
.venv/bin/housequant init
.venv/bin/housequant crawl --city sh --max-pages 2
.venv/bin/housequant crawl --city bj --dataset rent --max-pages 2
```

采集窗口出现验证时，请在该窗口自行完成，然后在运行终端输入 `continue`；输入 `stop` 会保存进度退出。恢复同一任务必须保留相同城市、范围、起始页和页数，并指定日志中的编号：

```sh
.venv/bin/housequant crawl --city sh --max-pages 2 --run-id 任务编号
.venv/bin/housequant quality
.venv/bin/housequant export --dataset listing --city sh --format csv
.venv/bin/housequant export --dataset developer_daily --format jsonl
```

`--url` 可指定页面中实际观察到的公开区域筛选地址。每次默认最多 10 页，建议先做 2 页限量试运行；默认页间隔 15 秒，可通过 `--delay` 调整；此速度尚未通过登录后连续多页实测。跨日试验请每次创建新任务，同任务恢复才使用旧编号。

可用 `--cookies-file /本机路径/cookies.json` 导入仅含链家域名的 Cookie 数组或 Playwright 登录状态文件中的 cookies；优先在专用采集窗口登录一次，由浏览器保存完整会话。Cookie 文件不要贴到聊天或上传代码仓库。

若普通浏览器可访问而 Chrome for Testing 采集窗口遇到验证服务错误，可做一次正式浏览器对照：

```sh
.venv/bin/housequant crawl --city sh --max-pages 2 --browser msedge --delay 45
```

`--browser` 支持 `chromium`（默认）、`chrome` 和 `msedge`；正式浏览器须已安装。Edge 默认使用 `.profiles/lianjia-msedge`，Chrome 使用 `.profiles/lianjia-chrome`，不会读取个人日常浏览器配置，也不会覆盖原采集会话。验证及登录仍由用户完成；浏览器切换不能保证解除限制。缺少所选浏览器时直接失败，不自动改用其他浏览器。请勿把 `--profile` 指向日常浏览器的个人配置目录。

## Codex 连接

全局 MCP 名称 `house_price_quant`，本地标准输入输出连接。新对话或刷新 MCP 后可要求：“检查本地房价数据质量”“查询上海挂牌历史”“导出地产股日行情”。MCP 查询不会启动网页采集；采集由上面的本地入口运行。

普通云端 ChatGPT 不能直接使用本机 stdio 服务，本次不部署云端连接。

## 解释边界

挂牌不等于成交，未观察到房源不等于售出。全市网页通常封顶 100 页，限量任务标记 CAPPED，不能据此计算全市场撤牌率。只允许两个完整且相同范围的任务比较。

租售比较要求社区 ID、卧室、面积带、时点、明确装修匹配，租赁仅用整租单点报价；各不少于 10 条只是展示下限，不代表统计充分。缺少条件或样本时不输出收益率。

财务历史查询同时限制公告日与本地获取版本日期。首次获取之前的历史不补造；现有旧财务数据无公告日，不能用于此查询。当前股票成分、未核验复权、镜像宏观资料及缺发布版本的数据不直接用于历史回测。当前没有真实住宅成交价格标签。

原旧 HTTP 抓取/切片辅助函数只保留供历史核对；日常采集使用 `housequant crawl`。`crawler/lianjia_pw.py` 和 `crawler/lianjia_rent.py` 的命令入口已转接至新采集器。原 `db/diff.py` 及旧数据库写入函数已拒绝生成未知覆盖范围的统计。

## 验证与稳定性

离线及真实 MCP 协议测试：`.venv/bin/python -m pytest -q`。原 `crawler/test_*.py` 是联网探针，不在默认离线测试集中。

当前已确认浏览器上海第一页、验证后的第二页可解析。人工浏览器导入与自动采集器恢复测试分别记录，不能当作同一项生产运行证明。跨日 3 天 / 7 次会话的稳定性证据仍待实际运行；本版本不承诺无人值守稳定取数。

采集会话在 `.profiles/lianjia`，公开页证据在 `data/evidence`，导出在 `exports`，这些目录与数据库均不进入 Git。部署前备份在 `backups` 与 `db/backups`。

## OneDrive统一工作目录

本项目的工作目录、监控和补充数据均已切换到当前OneDrive文件夹。换设备的环境与数据库接续说明见 docs/RESUME_ON_ANOTHER_DEVICE.md。另一工作流仅负责挂牌价和成交价；本工作流继续采集租金、社区与房屋属性、地理信息、流动性、区域需求、住宅供应、规划公共服务及公开融资税费资料。
