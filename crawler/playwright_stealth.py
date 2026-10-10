#!/usr/bin/env python3
"""Playwright 反检测辅助模块（对标 puppeteer-extra-plugin-stealth 的思路）。

核心目标：消除 Playwright/Chromium 自动化特征，让目标站点的 JS 指纹检测
（如链家的 hip.lianjia.com 风控）无法区分真实用户与自动化浏览器。

主要手段：
1. launch 参数：--disable-blink-features=AutomationControlled 等
2. context 参数：真实 viewport / UA / locale / timezone
3. add_init_script：在每个文档加载前注入补丁，隐藏 navigator.webdriver、
   伪造 plugins / languages / permissions / chrome runtime 等指纹点。

注意：本模块不保证 100% 绕过所有风控，仅消除"公开已知"的自动化特征。
对链家实测（2026-10-10）后结论见 docs/CRAWLER_NOTES.md。
"""

from __future__ import annotations

import random
from typing import Optional

# ---------------------------------------------------------------------------
# UA 池（与 lianjia_snapshot.USER_AGENTS 同步更新，保持两端一致）
# ---------------------------------------------------------------------------

STEALTH_USER_AGENTS: list[str] = [
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36 Edg/122.0.0.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 Safari/605.1.15",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
]

# 常见真实分辨率（宽, 高）
_VIEWPORTS: list[tuple[int, int]] = [
    (1920, 1080),
    (1680, 1050),
    (1536, 864),
    (1440, 900),
    (1366, 768),
    (1280, 800),
]

# ---------------------------------------------------------------------------
# init script：每个文档加载前注入，隐藏自动化指纹
# 参考：puppeteer-extra-plugin-stealth 的 evasions 集合
# ---------------------------------------------------------------------------

STEALTH_INIT_SCRIPT = r"""
// ---- 1. navigator.webdriver ----
// 最直接暴露自动化的属性。删除 getter 并定义为 undefined。
Object.defineProperty(navigator, 'webdriver', {
    get: () => undefined,
    configurable: true,
});

// ---- 2. window.chrome ----
// 真实 Chrome 有 window.chrome 对象（含 runtime 等），headless 默认缺失。
if (!window.chrome) {
    window.chrome = {};
}
if (!window.chrome.runtime) {
    window.chrome.runtime = {
        // 仅供检测脚本做 typeof 判断，不需要真实实现
        connect: function () {},
        sendMessage: function () {},
    };
}

// ---- 3. navigator.permissions.query ----
// headless 下 Notification.permission 与 query('notifications') 不一致会暴露。
const originalQuery = window.navigator.permissions &&
    window.navigator.permissions.query ?
    window.navigator.permissions.query.bind(window.navigator.permissions) : null;
if (originalQuery) {
    window.navigator.permissions.query = (parameters) => (
        parameters && parameters.name === 'notifications' ?
            Promise.resolve({ state: Notification.permission }) :
            originalQuery(parameters)
    );
}

// ---- 4. navigator.plugins ----
// headless 下 plugins.length === 0，真实浏览器通常有 PDF Viewer 等。
Object.defineProperty(navigator, 'plugins', {
    get: () => {
        const plugins = [
            { name: 'Chrome PDF Plugin', filename: 'internal-pdf-viewer', description: 'Portable Document Format' },
            { name: 'Chrome PDF Viewer', filename: 'mhjfbmdgcfjbbpaeojofohoefgiehjai', description: '' },
            { name: 'Native Client', filename: 'internal-nacl-plugin', description: '' },
        ];
        plugins.length = 3;
        return plugins;
    },
    configurable: true,
});

// ---- 5. navigator.languages ----
Object.defineProperty(navigator, 'languages', {
    get: () => ['zh-CN', 'zh', 'en-US', 'en'],
    configurable: true,
});

// ---- 6. WebGL vendor/renderer ----
// headless 常返回 'Google Inc. (SwiftShader)' 之类，改为常见真实值。
try {
    const getParameter = WebGLRenderingContext.prototype.getParameter;
    WebGLRenderingContext.prototype.getParameter = function (parameter) {
        // UNMASKED_VENDOR_WEBGL / UNMASKED_RENDERER_WEBGL
        if (parameter === 37445) return 'Intel Inc.';
        if (parameter === 37446) return 'Intel Iris OpenGL Engine';
        return getParameter.call(this, parameter);
    };
} catch (e) { /* WebGL 不可用时忽略 */ }

// ---- 7. navigator.hardwareConcurrency / deviceMemory ----
// headless 常为 0 或缺失，真实机器至少 4 核。
if (!navigator.hardwareConcurrency || navigator.hardwareConcurrency < 4) {
    Object.defineProperty(navigator, 'hardwareConcurrency', { get: () => 8, configurable: true });
}
if (!('deviceMemory' in navigator) || !navigator.deviceMemory) {
    Object.defineProperty(navigator, 'deviceMemory', { get: () => 8, configurable: true });
}

// ---- 8. 隐藏 Playwright/CDP 注入痕迹 ----
// Playwright 会在 window 上挂 __playwright__ 等属性（取决于版本），统一清理。
for (const k of Object.keys(window)) {
    if (/^__(playwright|puppeteer|selenium|webdriver)/i.test(k)) {
        try { delete window[k]; } catch (e) { /* ignore */ }
    }
}

// ---- 9. iframe contentWindow 检测 ----
// 某些风控脚本用 iframe.contentWindow.navigator.webdriver 二次校验。
// 已通过 defineProperty 全局覆盖 navigator 原型，iframe 会继承，无需额外处理。
"""


# ---------------------------------------------------------------------------
# launch / context 工厂
# ---------------------------------------------------------------------------


def build_launch_kwargs(headless: bool = True) -> dict:
    """生成 playwright.chromium.launch 的参数。"""
    return {
        "headless": headless,
        "args": [
            "--disable-blink-features=AutomationControlled",  # 关键：关闭自动化特性
            "--disable-dev-shm-usage",
            "--no-sandbox",
            "--disable-setuid-sandbox",
            "--disable-infobars",
            "--disable-background-networking",
            "--disable-default-apps",
            "--disable-extensions",
            "--disable-sync",
            "--disable-translate",
            "--metrics-recording-only",
            "--mute-audio",
            "--no-first-run",
            "--safebrowsing-disable-auto-update",
            # 不禁用 images / css：链家风控可能检测渲染完整性，且 followInfo 在 DOM 中
        ],
    }


def build_context_kwargs(user_agent: Optional[str] = None) -> dict:
    """生成 browser.new_context 的参数（真实用户环境）。"""
    width, height = random.choice(_VIEWPORTS)
    return {
        "user_agent": user_agent or random.choice(STEALTH_USER_AGENTS),
        "viewport": {"width": width, "height": height},
        "locale": "zh-CN",
        "timezone_id": "Asia/Shanghai",
        "color_scheme": "light",
        "device_scale_factor": 1,
        "is_mobile": False,
        "has_touch": False,
        "java_script_enabled": True,
        "accept_downloads": False,
        "extra_http_headers": {
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        },
    }


async def apply_stealth(context) -> None:
    """对 BrowserContext 应用反检测补丁（每个新文档加载前注入）。"""
    await context.add_init_script(STEALTH_INIT_SCRIPT)


async def random_mouse_jitter(page, moves: int = 3) -> None:
    """模拟人类鼠标微移动，降低行为检测命中率。

    Args:
        page: playwright Page 对象。
        moves: 移动次数（每次移动距离短、带随机停顿）。
    """
    viewport = page.viewport_size or {"width": 1440, "height": 900}
    x, y = viewport["width"] / 2, viewport["height"] / 2
    for _ in range(moves):
        dx = random.randint(-120, 120)
        dy = random.randint(-80, 80)
        x = max(0, min(viewport["width"], x + dx))
        y = max(0, min(viewport["height"], y + dy))
        try:
            await page.mouse.move(x, y, steps=random.randint(3, 8))
        except Exception:
            # 鼠标移动失败不影响主流程（页面可能已跳转）
            return
        # 短暂停顿，模拟人手
        import asyncio
        await asyncio.sleep(random.uniform(0.05, 0.2))
