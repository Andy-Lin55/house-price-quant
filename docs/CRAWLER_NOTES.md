# 链家挂牌爬虫 — 风控机制与抓取策略笔记

> 最后更新：2026-10-10（含 Playwright B+D 方案实测结论）

---

## 一、风控机制（实测确认）

### 1.1 现象
- **pg1**（`/ershoufang/pg1/`）：裸 HTTP / Playwright 均可正常抓取，HTTP 200，约 28-30 条/页。
- **pg2+**（`/ershoufang/pg2/` 及以后）：**一律 302 重定向**到 `https://hip.lianjia.com/captcha?location=...`。

### 1.2 拦截发生在哪一层？—— HTTP 层（服务端网关），非 JS 指纹

2026-10-10 对照实验（Playwright Chromium）：

| 实验组 | headless | 预热会话 | pg2 结果 |
|---|---|---|---|
| 1 | ✔ | ✘ | **CAPTCHA** |
| 2 | ✔ | ✔（先访问首页+pg1） | **CAPTCHA** |
| 3 | ✘（有头） | ✘ | **CAPTCHA** |
| 4 | ✘（有头） | ✔ | **CAPTCHA** |

补充诊断：
- 用 `page.on('response')` 抓到 pg2 的 **302 出现在 HTTP 响应层**（服务端直接返回），不是页面加载后的 JS 跳转。
- pg1 响应 **不 set-cookie**；URL 形态变体（无尾斜杠 / 加随机查询参数 / 伪造分区前缀）pg2 仍全部被拦。
- pg1 抓完冷却 30s 后 pg2 仍被拦；且 pg1 本身全程 200（**IP 未被整体封禁**）。

### 1.3 结论
链家对**未验证会话的 pg2+ 列表访问**实施的是 **网关级（WAF）拦截**，判定依据是 **IP / 账号信誉**，而**不是**浏览器 JS 指纹、headless 特征或 Cookie。

> ⚠️ 因此 **Playwright + stealth（B 方案）无法绕过 pg2+ 风控**。这不是实现问题，而是风控层级问题——浏览器自动化解决的是"JS 指纹检测"，而链家 pg2+ 用的是更上层的"服务端 IP/会话门禁"。

---

## 二、Playwright 绕过原理（适用边界）

Playwright 反检测（`crawler/playwright_stealth.py`）消除的是**客户端自动化特征**：

| 手段 | 作用 | 对链家 pg2+ 是否有效 |
|---|---|---|
| `--disable-blink-features=AutomationControlled` | 关闭浏览器自动化标志 | ❌（拦截在服务端，不看这个） |
| `add_init_script` 隐藏 `navigator.webdriver` | 删 JS 指纹点 | ❌ |
| 伪造 `plugins`/`languages`/`chrome.runtime`/WebGL vendor | 模拟真实浏览器环境 | ❌ |
| 真实 viewport / UA / locale / timezone | 环境一致性 | ❌ |
| 鼠标微移动 / 随机延时 | 行为模拟 | ❌ |

**适用边界**：这套对"前端 JS 指纹检测"类风控（如部分电商、社媒）有效；对链家这种"服务端网关按 IP/会话直接 302"的风控**无效**。

---

## 三、可行的全量抓取路径（按优先级）

| 方案 | 原理 | 成本 | 风险 | 状态 |
|---|---|---|---|---|
| **① 登录态 Cookie** | 登录链家账号后，pg2+ 通常放行（账号信誉替代 IP 信誉） | 低（手动登录一次，导出 Cookie 注入 context） | 账号可能被风控标记；需合规评估 | **推荐优先验证** |
| **② 优质住宅代理 IP 池** | 每个 IP 抓 pg1 + 少量页，轮换 IP 摊薄频率 | 高（住宅代理 ~$5-15/GB） | 代理质量参差；仍可能触发账号级拦截 | 备选 |
| **③ 打码平台（D 方案）** | 过 captcha 后获得会话令牌，继续翻页 | 中（~1-3分/次） | 对已验证的"指纹型滑块"有效，但对"IP门禁型302"**无效**（302 发生在出验证码之前） | 接口已预留，实测对 pg2+ 无效 |
| **④ 分区域/分商圈小列表** | 链家按商圈筛选的子列表每类 ≤100 页，但单类页数少 | 低 | 工作量大，需枚举商圈 | 可探索 |

> **当前结论**：在拿到登录态或代理池之前，**只有 pg1（每城约 28-30 条）可稳定抓取**。

---

## 四、当前爬虫能力（已交付）

### 4.1 文件
- `crawler/lianjia_pw.py` — Playwright 主爬虫（pg1 稳健；pg2+ 走"尝试→检测→退避→重建上下文→重试→partial"，不静默失败）
- `crawler/playwright_stealth.py` — 反检测辅助模块
- `crawler/test_pw.py` — 验证脚本（pg1 基线断言 + pg2 风控探针）
- `crawler/lianjia_snapshot.py` — 字段解析逻辑（被复用，含 followInfo / days_on_market）

### 4.2 用法
```bash
# 首次安装浏览器（只需一次，~180MB）
uv run --with playwright playwright install chromium

# 抓北京 pg1
uv run --with playwright python crawler/lianjia_pw.py --city bj --start-page 1 --max-pages 1

# 抓上海 pg1
uv run --with playwright python crawler/lianjia_pw.py --city sh --start-page 1 --max-pages 1

# 验证（pg1 基线 + pg2 探针）
uv run --with playwright python crawler/test_pw.py
```

### 4.3 输出
- `data/raw/{city}/{YYYY-MM-DD}_pg{start}-{end}.csv` — 原始快照（字段与 `fact_listing_snapshot` 对齐）
- `data/raw/{city}/.progress_{YYYY-MM-DD}.json` — 断点续传进度

### 4.4 实测数据（2026-10-10）
| 城市 | 页 | 条数 | 必填字段完整 | followInfo 解析率 |
|---|---|---|---|---|
| bj | pg1 | 28 | 28/28 (100%) | 28/28 (100%) |
| sh | pg1 | 28 | 28/28 (100%) | 27/28 (96.4%) |

---

## 五、断点续传

`ProgressTracker` 把已抓页码写入 `.progress_{date}.json`：
```json
{ "done_pages": [1, 2], "records": 60 }
```
- 中断后重跑（默认 `--resume`），自动从第一个未完成页继续。
- `--no-resume` 强制重抓。
- 已验证：完成 pg1-2 后 `next_todo(1,100)=3`，进程重启后进度正确恢复。

> 注：当前 pg2+ 被风控拦截，断点续传主要在"未来拿到登录态/代理后跑全量"时发挥作用——那时单批次可能被中断，续传可避免重抓。

---

## 六、打码平台接口预留（D 方案）

`crawler/lianjia_pw.py` 中的 `CaptchaSolver` 类是统一接口占位：
```python
class CaptchaSolver:
    async def solve_slider(self, page) -> bool:
        # 本期恒返回 False（不启用）
        # 二期接入：截图 → 上传打码平台 → 拿缺口坐标 → page.mouse 贝塞尔拖拽
```
- 通过 `--captcha-provider chaojiying --captcha-api-key XXX` 启用（本期不接）。
- **实测说明**：链家 pg2+ 的 302 发生在"出验证码之前"（服务端直接重定向），所以打码对当前 pg2+ **无解**；打码仅在"风控改为返回验证码页而非直接 302"或"成交页（二期）"场景才有用。

---

## 七、推荐抓取节奏（防封）

在能抓的范围内（当前=pg1），仍保持保守频率，避免连 pg1 都被封：

| 场景 | 频率 | 说明 |
|---|---|---|
| 日常快照 | 每城每天 pg1 一次 | 每页间 2-5s 随机延时（爬虫已内置） |
| 批量补抓 | 每 20 页休息 30-90s（内置 `REST_EVERY_N_PAGES`） | 未来全量时生效 |
| 命中 captcha | 退避 60-180s + 重建上下文，单页最多重试 2 次（内置） | 连续失败则停止本批次 |
| IP 保护 | 单 IP 每天总请求 ≤ 数百次 | 链家 pg1 已验证耐受到此量级 |

---

## 八、下一步（二期）

1. **验证登录态 Cookie 能否解锁 pg2+**（最高优先级，成本最低）：手动登录 → 导出 Cookie → `context.add_cookies()` → 重测 pg2。
2. 若登录态有效，扩展 `lianjia_pw.py` 支持 `--cookies-file`，跑全量（3900页/城，配合断点续传分批）。
3. 评估住宅代理池作为登录态的冗余。
4. 成交页（`chengjiao`）有独立 captcha，二期单独处理（届时打码平台可能真正派上用场）。
