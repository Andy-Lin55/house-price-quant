# 在另一台设备继续房产研究

统一工作目录为 OneDrive 的“投资/量化宏观/house_price_quant”。等待 OneDrive 完成该目录下载，再打开此文件夹继续；脚本按自身位置定位数据，不依赖 Downloads 路径。

研究代码、原始证据、清洗数据、导出及报告均在此目录。个人浏览器登录状态和运行环境属于设备本地配置；在新设备重新建立环境，已有 .venv 不应作为跨设备可移植环境。项目已有 uv.lock，可在该目录用 uv sync --locked --extra dev --extra finance 重建。新设备的本地 MCP 配置和 Codex 定时任务需要指向该设备实际项目路径；它们是本机应用设置，不是 OneDrive 数据文件。

每小时的监控会更新 data/monitor/LATEST.md、gap_status.csv 及任务队列。已确认分工：另一工作流只负责挂牌价和成交价，本工作流负责其他所有可公开获取的数据。

数据库一致快照位于 db/portable/house_latest.db，原库有变化时由监控以 SQLite 一致备份生成并检查完整性。快照不依赖原库的 WAL 文件，可用于另一设备的只读研究。两台设备不要同时写同一个同步数据库；若准备继续采集，先在本机检查数据库完整性并确保另一设备已停止写入。

只读检查与当前数据盘点：python3 analysis/monitor_v1/monitor.py --once。非价格属性与挂牌过程提取：python3 analysis/monitor_v1/collect_nonprice.py。可打开 data/monitor/LATEST.md 查看当前还缺什么。
