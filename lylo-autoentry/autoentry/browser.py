"""Read an operator's current order list using a dedicated Playwright profile."""

import asyncio
import time
from pathlib import Path
from urllib.parse import urlsplit

from playwright.async_api import Error, TimeoutError as BrowserTimeout, async_playwright


def demo_config():
    columns = [
        ("Booking ID", "id"), ("Booking Date", "booked"), ("Customer Name", "name"),
        ("Contact Number", "phone"), ("Pickup Date", "date"), ("Pickup Time", "time"),
        ("Pickup Location", "pickup"), ("Drop-off Location", "dropoff"),
        ("Flight Number", "flight"), ("Passenger Count", "count"),
        ("Vehicle Type", "vehicle"), ("Booking Status", "status"), ("Remarks", "remarks"),
    ]
    fields = []
    for name, key in columns:
        on_list = key in {"id", "booked", "name", "status"}
        fields.append(dict(name=name, source="list" if on_list else "detail",
                           selector="." + key if on_list else f'[data-field="{key}"]', attr=""))
    return dict(row="tbody tr.order", detail="a.detail", next="#next",
                wait_ms=10000, delay_ms=350, max_pages=10, max_rows=0, fields=fields)


def _origin(url):
    try:
        parts = urlsplit(url)
        if (parts.scheme in ("http", "https") and parts.hostname and
                parts.username is None and parts.password is None and "\\" not in url and
                not any(char.isspace() for char in url)):
            return parts.scheme, parts.hostname, parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError:
        pass
    raise ValueError("请输入有效的 HTTP 或 HTTPS 地址，登录信息请在浏览器中填写。")


def _selector(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("请填写行和字段选择器。")
    value = value.strip()
    if value.startswith(("/", "./", "(//")):
        return "xpath=" + value
    if value.startswith(("xpath=", "css=")):
        return value
    return "css=" + value


def _number(config, key, default, low, high):
    try:
        n = int(config.get(key, default))
        if low <= n <= high:
            return n
    except (TypeError, ValueError):
        pass
    raise ValueError(f"{key} 需在 {low} 至 {high} 之间。")


def _fields(config):
    groups = {"list": [], "detail": []}
    names = set()
    for field in config.get("fields", []):
        name = field.get("name", "").strip()
        source = field.get("source", "list")
        if not name or name in names or source not in groups:
            raise ValueError("字段名称必须填写且互不重复。来源请选择列表或详情。")
        names.add(name)
        groups[source].append((name, _selector(field.get("selector")), field.get("attr", "").strip()))
    if not names:
        raise ValueError("请至少配置一个采集字段。")
    if groups["detail"] and not config.get("detail"):
        raise ValueError("使用详情字段时，请填写详情链接选择器。")
    return groups


# These signals only interrupt the task. The operator handles login and verification.
_GATE = (
    'input[type=password]:visible, input[autocomplete=one-time-code]:visible, '
    'iframe[src*="captcha" i]:visible, iframe[title*="challenge" i]:visible, '
    'iframe[src*="challenges.cloudflare.com"]:visible, [data-login-required]:visible, '
    'input[name*="captcha" i]:visible, [id*="captcha" i]:visible'
)

# Compare both labels and link targets. A list that refreshes or reorders while
# details are loading could otherwise pair one passenger with another booking.
_ROW_SIGNATURE = """els => els.map(el =>
    JSON.stringify([el.innerText, Array.from(el.querySelectorAll('a'), a => a.href)]))"""


async def _read(scope, fields):
    values = {}
    for name, selector, attr in fields:
        elements = scope.locator(selector)
        # A single DOM operation avoids a timeout per missing optional field.
        result = await elements.evaluate_all("""(nodes, attr) => nodes.slice(0, 2).map(el => {
            if (el.matches('input[type=password], input[autocomplete=one-time-code]')) return '';
            if (attr === 'value' && 'value' in el) return el.value;
            if (attr) return el.getAttribute(attr) || '';
            return el.innerText ?? el.textContent ?? '';
        })""", attr)
        if len(result) > 1:
            raise ValueError("某字段匹配到多个元素。请缩小字段选择器范围后重试。")
        values[name] = str(result[0]).strip() if result else ""
    return values


class Browser:
    def __init__(self, profile: Path, headless=False):
        self.profile = profile
        self.headless = headless
        self._playwright = self.context = self.page = None
        self._channel = self._origin = None

    async def close(self):
        try:
            if self.context:
                await self.context.close()
        except Error:
            pass
        finally:
            if self._playwright:
                await self._playwright.stop()
            self._playwright = self.context = self.page = None

    async def open(self, url, channel):
        origin = _origin(url)
        if channel not in ("chrome", "chromium"):
            raise ValueError("请选择 Chrome 或 Chromium。")
        if not self.context or channel != self._channel or not self.context.pages:
            await self.close()
            try:
                self._playwright = await async_playwright().start()
                self.context = await self._playwright.chromium.launch_persistent_context(
                    str(self.profile), channel=channel, headless=self.headless,
                    accept_downloads=False, no_viewport=True,
                )
                self.page = self.context.pages[0] if self.context.pages else await self.context.new_page()
                self._channel = channel
            except Error:
                await self.close()
                raise ValueError("无法启动浏览器。请检查安装，关闭占用专用配置的窗口后重试。") from None
        try:
            if not self.page or self.page.is_closed():
                self.page = await self.context.new_page()
            self._origin = origin
            await self.page.bring_to_front()
            await self.page.goto(url, wait_until="domcontentloaded", timeout=45000)
        except Error:
            raise ValueError("页面打开失败。请检查网络、网址和浏览器窗口后重试。") from None

    def _same_site(self, url):
        if _origin(url) != self._origin:
            raise ValueError("地址已跨站。请在原窗口完成登录，并返回原网站的订单页。")

    async def _gate(self, page, progress, count):
        paused = False
        while True:
            title = (await page.title()).casefold()
            blocked = any(word in title for word in (
                "just a moment", "verify you are human", "security check", "人机验证", "安全验证",
                "sign in", "log in", "登录", "captcha", "two-factor authentication",
            ))
            if not blocked and not await page.locator(_GATE).count():
                return paused
            await page.bring_to_front()
            await progress("请在采集窗口手动完成登录或验证，返回对应页面后点继续。", count, True)
            paused = True

    async def _wait_records(self, page, selector, wait, progress, count, previous=None):
        deadline = time.monotonic() + wait / 1000
        rows = page.locator(selector)
        last = None
        while True:
            if await self._gate(page, progress, count):
                deadline = time.monotonic() + wait / 1000
            self._same_site(page.url)
            signature = await rows.evaluate_all(_ROW_SIGNATURE)
            if signature and signature != previous and (signature == last or time.monotonic() >= deadline):
                return rows, signature
            last = signature
            if time.monotonic() >= deadline:
                if previous:
                    raise ValueError("翻页后订单列表未更新。请检查下一页按钮和等待时间。")
                raise ValueError("未找到订单。请确认登录、列表所在页面、行选择器和等待时间。")
            await asyncio.sleep(.15)

    async def _detail(self, link, fields, wait, progress, count):
        self._same_site(link)
        page = await self.context.new_page()
        try:
            # Retry only one transient connection error. Access denials require manual review.
            for attempt in range(2):
                try:
                    response = await page.goto(link, wait_until="domcontentloaded", timeout=wait)
                    break
                except Error:
                    if attempt:
                        raise ValueError("详情页连接失败。请检查链接、网络或增加等待时间。") from None
                    await asyncio.sleep(1)
            resumed = await self._gate(page, progress, count)
            if response and response.status >= 400 and not resumed:
                raise ValueError(f"详情页返回 HTTP {response.status}。请检查权限或稍后重试。")
            deadline = time.monotonic() + wait / 1000
            while True:
                if await self._gate(page, progress, count):
                    deadline = time.monotonic() + wait / 1000
                self._same_site(page.url)
                # Wait for late-rendered fields, accepting absent optional fields at timeout.
                present = [await page.locator(selector).count() for _, selector, _ in fields]
                if all(present) or time.monotonic() >= deadline:
                    if not any(present):
                        raise ValueError("详情页没有匹配字段。请检查登录状态、详情链接及选择器。")
                    values = await _read(page, fields)
                    self._same_site(page.url)
                    return values
                await asyncio.sleep(.2)
        finally:
            if not page.is_closed():
                await page.close()

    async def extract(self, config, progress):
        if not self.page or self.page.is_closed():
            raise ValueError("请先打开采集浏览器，手动登录并进入订单列表。")
        try:
            return await self._extract(config, progress)
        except BrowserTimeout:
            raise ValueError("等待页面超时。请检查是否有弹窗、登录提示或选择器失效。") from None
        except Error:
            raise ValueError("读取失败。请检查浏览器窗口、网络、CSS 或 XPath 选择器后重试。") from None
        except (AttributeError, TypeError):
            raise ValueError("采集配置格式错误。请检查字段与选择器。") from None

    async def _extract(self, config, progress):
        page = self.page
        fields = _fields(config)
        selector = _selector(config.get("row"))
        detail = _selector(config["detail"]) if fields["detail"] else None
        next_button = _selector(config["next"]) if config.get("next") else None
        wait = _number(config, "wait_ms", 10000, 1, 120000)
        delay = _number(config, "delay_ms", 350, 0, 60000) / 1000
        limit = _number(config, "max_rows", 0, 0, 100000)
        pages = _number(config, "max_pages", 1, 1, 1000)
        results = []
        previous = None
        seen = set()
        for number in range(1, pages + 1):
            await progress(f"正在读取第 {number} 页", len(results))
            rows, signature = await self._wait_records(page, selector, wait, progress, len(results), previous)
            if tuple(signature) in seen:
                raise ValueError("分页返回了已读取的页面。请检查下一页规则。")
            seen.add(tuple(signature))
            for index in range(len(signature)):
                await progress(f"第 {number} 页 · 第 {index + 1} / {len(signature)} 条", len(results))
                await self._gate(page, progress, len(results))
                self._same_site(page.url)
                row = rows.nth(index)
                values = await _read(row, fields["list"])
                if detail:
                    target = row.locator(detail)
                    if await target.count() != 1:
                        raise ValueError("每行需要匹配一个详情链接。请检查详情选择器。")
                    link = await target.evaluate("el => el.getAttribute('href') ? el.href : ''", timeout=wait)
                    if not link:
                        raise ValueError("未找到详情地址。请选择带 href 的详情链接。")
                    await asyncio.sleep(delay)
                    values.update(await self._detail(link, fields["detail"], wait, progress, len(results)))
                    await page.bring_to_front()
                self._same_site(page.url)
                if await row.evaluate_all(_ROW_SIGNATURE) != [signature[index]]:
                    raise ValueError("采集期间列表内容发生变化。请固定筛选条件，回到起始页后重试。")
                results.append(values)
                if limit and len(results) >= limit:
                    return results
            if not next_button or number == pages:
                break
            button = page.locator(next_button)
            if not await button.count():
                break
            if await button.count() != 1:
                raise ValueError("请将下一页选择器缩小到一个按钮。")
            if (not await button.is_visible() or not await button.is_enabled() or
                    await button.get_attribute("aria-disabled") == "true" or
                    "disabled" in (await button.get_attribute("class") or "").split()):
                break
            href = await button.evaluate("el => el.href || ''", timeout=wait)
            if href:
                self._same_site(href)
            await asyncio.sleep(delay)
            await button.click(timeout=wait)
            previous = signature
        return results
