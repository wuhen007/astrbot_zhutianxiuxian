"""面板渲染管线：Jinja2 模板 → HTML → Playwright 截图 PNG。

- async API + 常驻浏览器实例（lazy 启动，进程内复用）
- 任何渲染失败返回 None，调用方必须回退纯文本（官方平台图片链路不稳）
- 输出 PNG 带随机后缀，避免并发渲染互相覆盖；同名前缀的旧图超过 10 分钟自动清理
"""

from __future__ import annotations

import base64
import time
import uuid
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any

from astrbot.api import logger
from jinja2 import Environment, FileSystemLoader, select_autoescape

from .number_format import format_large_number

TEMPLATE_DIR = Path(__file__).parent.parent / "templates"
ASSET_DIR = Path(__file__).parent.parent / "assets"

STALE_SECONDS = 600.0

_env: Environment | None = None
_pw = None
_browser = None


def _format_large_template_value(value: Any) -> Any:
    """Keep large numeric values compact in every rendered player panel."""
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        return value
    try:
        return format_large_number(value) if abs(value) >= 10**8 else value
    except (ArithmeticError, TypeError, ValueError):
        return value


def _jinja() -> Environment:
    global _env
    if _env is None:
        _env = Environment(
            loader=FileSystemLoader(str(TEMPLATE_DIR)),
            autoescape=select_autoescape(["html"]),
            trim_blocks=True,
            lstrip_blocks=True,
            finalize=_format_large_template_value,
        )
    return _env


@lru_cache(maxsize=64)
def asset_data_uri(rel: str) -> str:
    """把 assets/ 下的图片转为 data URI（Playwright set_content 读不了相对路径）。"""
    p = ASSET_DIR / rel
    if not p.exists():
        return ""
    try:
        return "data:image/webp;base64," + base64.b64encode(p.read_bytes()).decode()
    except Exception:
        return ""


async def _get_browser():
    global _pw, _browser
    if _browser is not None and _browser.is_connected():
        return _browser
    from playwright.async_api import async_playwright

    _pw = await async_playwright().start()
    launch_args = ["--no-sandbox", "--disable-gpu"]
    try:
        _browser = await _pw.chromium.launch(args=launch_args)
    except Exception as chromium_error:
        # AstrBot on Windows often has Edge installed even when Playwright's
        # bundled Chromium has not been downloaded. Keep image panels usable.
        for channel in ("msedge", "chrome"):
            try:
                _browser = await _pw.chromium.launch(channel=channel, args=launch_args)
                break
            except Exception:
                continue
        if _browser is None:
            raise chromium_error
    return _browser


async def render_png(html: str, out_path: Path, width: int = 520) -> Path | None:
    """截图 #panel 元素。失败返回 None（调用方回退纯文本）。"""
    page = None
    try:
        browser = await _get_browser()
        page = await browser.new_page(
            viewport={"width": width, "height": 200},
            device_scale_factor=2,
        )
        await page.set_content(html, wait_until="load")
        el = await page.query_selector("#panel")
        if el is None:
            return None
        await el.screenshot(path=str(out_path))
        return out_path if out_path.exists() else None
    except Exception as exc:
        logger.warning(f"面板截图失败：{exc}")
        return None
    finally:
        if page is not None:
            try:
                await page.close()
            except Exception:
                pass


def _prune(out_dir: Path, name: str, keep: Path) -> None:
    """清掉同名前缀的陈旧图片，避免随机文件名堆积。"""
    now = time.time()
    for old in out_dir.glob(f"{name}-*.png"):
        if old == keep:
            continue
        try:
            if now - old.stat().st_mtime > STALE_SECONDS:
                old.unlink()
        except OSError:
            pass


async def render_panel(
    name: str, data: dict[str, Any], out_dir: Path, width: int = 520,
) -> Path | None:
    """渲染具名面板。out_dir 为图片输出目录（会自动创建）。"""
    try:
        template = _jinja().get_template(f"{name}.html")
        html = template.render(**{**data, "panel_width": width})
    except Exception as exc:
        logger.warning(f"面板模板渲染失败（{name}）：{exc}")
        return None
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{name}-{uuid.uuid4().hex[:12]}.png"
    png = await render_png(html, out, width=width)
    if png is not None:
        _prune(out_dir, name, png)
    return png


async def shutdown() -> None:
    """插件卸载时释放浏览器。"""
    global _pw, _browser
    try:
        if _browser is not None:
            await _browser.close()
            _browser = None
        if _pw is not None:
            await _pw.stop()
            _pw = None
    except Exception:
        pass
