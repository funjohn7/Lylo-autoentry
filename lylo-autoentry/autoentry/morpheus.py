"""Read the operator-visible Morpheus pages and prepare WhatsApp Web notifications."""
import asyncio
import os
from datetime import datetime, timedelta, timezone
import re
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit

from playwright.async_api import Error as BrowserError, expect
from .browser import Browser

SG = timezone(timedelta(hours=8))
ORIGIN = "https://morpheus.swatmobility.com"
WA = "https://web.whatsapp.com"
STAMP = re.compile(r"Showing\s+([\d,]+)\s*[-–]\s*([\d,]+)\s+of\s+([\d,]+)", re.I)
FINAL = re.compile(r"cancel|complet|no.show|reject|expired|deleted|failed", re.I)
UUID = r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"


def project_scope():
    scope = {
        "projectId": os.getenv("MORPHEUS_PROJECT_ID", "").strip(),
        "organizationId": os.getenv("MORPHEUS_ORGANIZATION_ID", "").strip(),
    }
    if not all(re.fullmatch(UUID, value) for value in scope.values()):
        raise ValueError("请先配置 Morpheus 项目和组织 / Configure MORPHEUS_PROJECT_ID and MORPHEUS_ORGANIZATION_ID")
    return scope


def passenger_list():
    return ORIGIN + "/v2/passengers?" + urlencode(project_scope())


def now():
    return datetime.now(SG)


def day(text):
    try:
        return datetime.strptime(text.strip().split(", ")[-1], "%d %b %Y").date()
    except ValueError:
        raise ValueError("无法确认行程日期") from None


def mobile(raw):
    digits = re.sub(r"[\s()-]", "", raw)
    if re.fullmatch(r"[89]\d{7}", digits):
        return "+65" + digits
    if re.fullmatch(r"\+[1-9]\d{6,14}", digits):
        return digits
    return ""


def message(pickup, plate):
    clock = pickup.strftime("%I:%M %p").lstrip("0")
    return (f"Hi, this is Lylo Transport Operator.\n\nPlease be informed that your pick up time "
            f"is at {clock} on {pickup:%d %b %Y} (Singapore time).\n\n"
            f"The car plate number for your transport later is {plate}.")


def detail_link(href, prefix):
    parts = urlsplit(urljoin(ORIGIN, href))
    match = re.fullmatch(prefix + "/(" + UUID + ")/?", parts.path)
    query = parse_qs(parts.query)
    scope = project_scope()
    if (parts.scheme != "https" or parts.netloc != urlsplit(ORIGIN).netloc or not match or
            any(query.get(k, [v]) != [v] for k, v in scope.items())):
        raise ValueError("Morpheus 工作范围或详情链接已变化")
    return match[1], ORIGIN + parts.path + "?" + urlencode(scope)


async def goto(page, url):
    await page.goto(url, wait_until="domcontentloaded")
    if urlsplit(url).netloc != urlsplit(page.url).netloc:
        raise ValueError("请在专用窗口登录 Morpheus")


async def pager(page):
    summary = page.get_by_text(STAMP)
    empty = page.get_by_text(re.compile(r"^(?:There are )?No (?:matching )?(?:data|trips|records|results|passengers)(?: found| available| to display| to show)?[.!]?$", re.I))
    await summary.or_(empty).first.wait_for(timeout=15000)
    if not await summary.count():
        return 0, 0, 0
    return tuple(int(s.replace(",", "")) for s in STAMP.search(await summary.inner_text()).groups())


async def advance(page, previous):
    signature = """() => {
      const rows = [...document.querySelectorAll('tbody > tr')].filter(r =>
        [...r.querySelectorAll('button')].some(b=>b.innerText.trim()==='more_vert'));
      return rows.map(r=>r.innerText).join('|');
    }"""
    previous_rows = await page.evaluate(signature)
    next_page = page.get_by_test_id("next")
    if not await next_page.count():
        next_page = page.get_by_text("chevron_right", exact=True)
    await next_page.click()
    next_start = previous[1] + 1
    await page.get_by_text(re.compile(rf"Showing\s+(?:{next_start}|{next_start:,})\s*[-–]", re.I)).wait_for()
    if previous_rows:
        await page.wait_for_function("old => {const s=("+signature+")();return !!s && s!==old}", arg=previous_rows)

async def menu_link(page, button, label, path):
    await button.click()
    link = page.get_by_role("link", name=label, exact=True)
    await link.wait_for()
    href = await link.get_attribute("href")
    # RMWC handles Escape only when focus is inside the portal menu.
    await link.press("Escape")
    if await link.is_visible():
        await page.locator("body").dispatch_event("click")
    await link.wait_for(state="hidden", timeout=3000)
    if not href:
        raise ValueError("Morpheus 工作范围或详情链接已变化")
    return detail_link(href, path)


def value(page, label):
    return page.locator("dt").filter(has_text=re.compile("^" + re.escape(label) + "$")).locator("xpath=following-sibling::dd[1]")


async def phone(page):
    await page.get_by_role("button", name="Profile", exact=True).click()
    label = page.get_by_text("Mobile", exact=True).and_(page.locator("dt"))
    await label.wait_for()
    field = value(page, "Mobile")
    await field.wait_for(state="attached")
    if "*" in await field.inner_text():
        # The live Material icon is aria-hidden, so the reveal button has no accessible name.
        reveal = field.locator("button").filter(has_text=re.compile(r"^\s*visibility\s*$"))
        if await reveal.count() == 1:
            await reveal.click()
            try:
                await field.get_by_text(re.compile(r"\+?\d[\d ()-]{6,}")).first.wait_for(timeout=3000)
            except BrowserError:
                pass
    raw = await field.inner_text()
    return mobile(raw.replace("visibility_off", "").replace("visibility", "").strip())


async def trip_details(page, url, expected_date):
    await goto(page, url)
    await value(page, "Pickup Date").wait_for()
    trip_day = day(await value(page, "Pickup Date").inner_text())
    if trip_day != expected_date:
        raise ValueError("行程日期与详情不一致")
    status = await value(page, "Status").inner_text()
    if FINAL.search(status):
        return None
    # The details page contains Requested and Offered blocks. Read the labelled
    # pickup from the same Offered section as the vehicle.
    vehicle = value(page, "Vehicle No.")
    if await vehicle.count() == 1:
        block = vehicle.locator("xpath=parent::dl/parent::*")
        heading = block.locator("xpath=preceding-sibling::*[1]")
    else:
        heading = page.get_by_text("Offered",exact=True)
    if await heading.count() != 1 or (await heading.inner_text()).strip() != "Offered":
        raise ValueError("无法确认 Offered 接车时间")
    block = heading.locator("xpath=following-sibling::*[1]")
    plate_field = value(block, "Vehicle No.")
    pickup = value(block, "Pickup").locator(":scope > span").first
    if not await pickup.count():
        raise ValueError("无法确认 Offered 接车时间")
    clock = (await pickup.inner_text()).strip()
    if not re.fullmatch(r"(?:[01]?\d|2[0-3]):[0-5]\d", clock):
        raise ValueError("无法确认 Offered 接车时间")
    stamp = datetime.combine(trip_day, datetime.strptime(clock, "%H:%M").time(), SG)
    if stamp <= now():
        return None
    plate = (await plate_field.inner_text()).strip().upper() if await plate_field.count() == 1 else ""
    if not re.fullmatch(r"(?=[A-Z0-9 -]*\d)(?=[A-Z0-9 -]*[A-Z])[A-Z0-9][A-Z0-9 -]{1,13}", plate):
        plate = ""
    return stamp, plate


class Morpheus:
    def __init__(self, root, headless, db):
        self.source = Browser(root / "morpheus", headless)
        self.whatsapp = Browser(root / "whatsapp", headless)
        self.db = db
        db.execute("""CREATE TABLE IF NOT EXISTS passenger_notices(
            passenger TEXT, trip TEXT, phone TEXT, pickup TEXT, plate TEXT,
            state TEXT, reason TEXT, PRIMARY KEY(passenger,trip))""")
        with db:
            db.execute("UPDATE passenger_notices SET state='unknown', reason='发送中断，请核对聊天记录' WHERE state='sending'")
        db.execute("""CREATE TABLE IF NOT EXISTS notice_failures(
            passenger TEXT, trip TEXT, phone TEXT, reason TEXT,
            PRIMARY KEY(passenger,trip))""")
        self.task = None
        self.progress = ""
        self.problem = ""
        self.scanned = 0
        self.scope = ""
        self.preview = set()
        self.issues = []

    async def close(self):
        if self.task and not self.task.done():
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
        await self.source.close()
        await self.whatsapp.close()

    def busy(self):
        return bool(self.task and not self.task.done())

    def start(self, operation, *args):
        if self.busy():
            raise ValueError("已有通知任务正在运行")
        self.problem = ""
        self.progress = "正在处理"
        async def run():
            try:
                await operation(*args)
            except (BrowserError, AssertionError, asyncio.TimeoutError):
                self.problem = "页面未就绪，请检查登录、分页和可见字段后重试"
            except ValueError as exc:
                self.problem = str(exc)
            except Exception:
                self.problem = "处理失败，请检查工作台窗口后重试"
            finally:
                self.progress = ""
        self.task = asyncio.create_task(run())

    def status(self):
        rows = []
        for p, t, n, stamp, plate, state, reason in self.db.execute(
                "SELECT * FROM passenger_notices ORDER BY pickup,passenger,trip"):
            dt = datetime.fromisoformat(stamp)
            if state in {"ready", "blocked"} and ((p,t) not in self.preview or dt <= now()):
                continue
            rows.append(dict(passenger=p, trip=t, phone=n, pickup=stamp, plate=plate, state=state,
                             reason=reason, message=message(dt,plate) if plate else ""))
        failures = [dict(passenger=p,trip=t,phone=n,reason=r) for p,t,n,r in
                    self.db.execute("SELECT * FROM notice_failures ORDER BY phone,trip")]
        return dict(rows=rows, failures=failures, issues=self.issues, busy=self.busy(), progress=self.progress, problem=self.problem, scanned=self.scanned, scope=self.scope, found=len(self.preview))

    async def open(self, site):
        browser, url = (self.source, passenger_list()) if site == "source" else (self.whatsapp, WA)
        await browser.open(url, "chrome")

    async def scan(self, first=1, limit=0, field=None, targets=()):
        self.progress = "正在扫描"
        self.preview.clear()
        self.scope = "specific" if field else "all"
        self.scanned = 0
        self.issues = []
        if not self.source.context or not self.source.context.pages:
            raise ValueError("请在专用窗口登录 Morpheus")
        pages = []
        wanted = {v.strip().casefold() for v in targets if v.strip()}
        if field and not wanted:
            raise ValueError("请先输入指定乘客名单")
        try:
            for _ in range(3):
                pages.append(await self.source.context.new_page())
            listing, person, detail = pages
            await goto(listing, passenger_list())
            consecutive_errors = 0
            async for pid, url in self.passengers(listing, first, field, wanted):
                for attempt in range(2):
                    try:
                        await goto(person, url)
                        await person.get_by_role("button", name="Trips", exact=True).click()
                        items = await self.future(person, detail, pid, scanning=True)
                        if items:
                            number = await phone(person)
                            self.publish({(pid, tid): (number, pickup.isoformat(), plate)
                                          for tid, (pickup, plate) in items.items()})
                        consecutive_errors = 0
                        break
                    except (BrowserError, AssertionError):
                        if urlsplit(person.url).path.rstrip("/") != urlsplit(url).path.rstrip("/"):
                            raise ValueError("请在专用窗口登录 Morpheus") from None
                        if attempt:
                            self.issues.append(dict(passenger=pid, trip="", reason="无法读取乘客资料或行程"))
                            consecutive_errors += 1
                            if consecutive_errors >= 3:
                                raise ValueError("连续三位乘客读取失败，请检查 Morpheus 窗口") from None
                self.scanned += 1
                if limit and self.scanned >= limit:
                    break
        finally:
            for page in pages:
                await page.close()

    async def passengers(self, listing, first, field, wanted):
        matches = {}
        seen = set()
        previous = None
        while True:
            start, end, total = await pager(listing)
            if previous and (total != previous[2] or start != previous[1] + 1):
                raise ValueError("乘客分页已变化，请重新扫描")
            if not total or first > total:
                break
            buttons = listing.get_by_role("button", name="more_vert", exact=True)
            await expect(buttons).to_have_count(end - start + 1, timeout=15000)
            values = None
            if field:
                table = listing.locator("table").filter(has=buttons.first)
                values = await table.evaluate("""(table,field) => {
                  const headers = [...table.tHead.rows[0].cells];
                  const columns = headers.map((h,i)=>h.innerText.trim()===field?i:-1).filter(i=>i>=0);
                  if (columns.length !== 1) return null;
                  return [...table.tBodies[0].rows].map(row=>row.cells[columns[0]].innerText.trim());
                }""", field)
                if values is None:
                    raise ValueError("请在 Morpheus 显示匹配列 / Show the match column: " + field)
                if len(values) != end - start + 1:
                    raise ValueError("乘客分页已变化，请重新扫描")
            for index in range(max(first,start), end+1):
                key = values[index-start].casefold() if values is not None else None
                if field and key not in wanted:
                    continue
                pid, url = await menu_link(listing, buttons.nth(index-start), "View", "/v2/passengers")
                if pid in seen:
                    raise ValueError("乘客分页已变化，请重新扫描")
                seen.add(pid)
                if field:
                    matches.setdefault(key, []).append((pid, url))
                else:
                    yield pid, url
            if end >= total:
                break
            previous = start, end, total
            await advance(listing, previous)

        # Resolve the entire roster before making any targeted result eligible for sending.
        if field:
            unique = []
            for key in sorted(wanted):
                hits = matches.get(key, [])
                if len(hits) == 1:
                    unique.append(hits[0])
                    continue
                reason = ("匹配到多位乘客，请使用唯一 Employee ID / Ambiguous passenger" if hits
                          else "未找到乘客 / Passenger not found")
                self.issues.append(dict(passenger=key, trip="", reason=reason))
            if not unique:
                raise ValueError(self.issues[0]["reason"])
            for passenger in unique:
                yield passenger

    def publish(self, pending):
        with self.db:
            for (pid,tid),(number,stamp,plate) in pending.items():
                reason = "缺少完整手机号" if not number else "缺少车牌号" if not plate else ""
                if self.db.execute("""SELECT 1 FROM passenger_notices WHERE passenger LIKE 'api:%'
                    AND phone=? AND pickup=? AND state IN ('sending','sent','delivered','unknown')""",
                    (number,stamp)).fetchone():
                    reason = "已有 API 发送记录，请核对 / Existing API send record"
                self.db.execute("""INSERT INTO passenger_notices VALUES(?,?,?,?,?,?,?)
                    ON CONFLICT(passenger,trip) DO UPDATE SET phone=excluded.phone,
                    pickup=excluded.pickup, plate=excluded.plate, state=excluded.state, reason=excluded.reason
                    WHERE passenger_notices.state IN ('ready','blocked','failed','expired')""",
                    (pid,tid,number,stamp,plate,"blocked" if reason else "ready",reason))
        self.preview.update(pending)

    async def future(self, person, detail, pid, scanning=False):
        items = {}
        previous = None
        while True:
            start,end,total = await pager(person)
            if not total:
                return items
            if previous and (previous[2] != total or start != previous[1]+1):
                raise ValueError("行程分页已变化，请重新扫描")
            rows = person.locator("table > tbody > tr").filter(has=person.get_by_role("button",name="more_vert",exact=True))
            await expect(rows).to_have_count(end-start+1, timeout=15000)
            table = rows.first.locator("xpath=ancestor::table[1]")
            labels = [s.strip().split("\n")[0] for s in await table.locator("thead tr").first.locator(":scope > *").all_inner_texts()]
            date_col = labels.index("Date") if "Date" in labels else -1
            if date_col < 0:
                raise ValueError("未找到行程日期列")
            state_col = labels.index("State") if "State" in labels else -1
            summaries = await rows.evaluate_all("""(rows, cols) => rows.map(row => [
                row.cells[cols.date].innerText, row.cells[cols.state]?.innerText || ''
            ])""", {"date": date_col, "state": state_col})
            for index, (raw_date, state) in enumerate(summaries):
                date = day(raw_date)
                if date < now().date() or FINAL.search(state):
                    continue
                row = rows.nth(index)
                tid,url = await menu_link(person,row.get_by_role("button",name="more_vert",exact=True),
                                          "View details","/v2/service_sessions/trip-detail")
                try:
                    result = await trip_details(detail,url,date)
                except ValueError as exc:
                    if not scanning:
                        raise
                    self.issues.append(dict(passenger=pid,trip=tid,reason=str(exc)))
                    continue
                if result:
                    items[tid] = result
            if end >= total:
                return items
            previous = start,end,total
            await advance(person, previous)

    def record(self, pid, tid, state, reason):
        with self.db:
            if state == "failed":
                self.db.execute("""INSERT OR REPLACE INTO notice_failures
                    SELECT passenger,trip,phone,? FROM passenger_notices WHERE passenger=? AND trip=?""",
                    (reason,pid,tid))
            if state in {"sent","delivered"}:
                self.db.execute("DELETE FROM notice_failures WHERE passenger=? AND trip=?", (pid,tid))
            self.db.execute("UPDATE passenger_notices SET state=?,reason=? WHERE passenger=? AND trip=?",
                            (state,reason,pid,tid))

    async def send(self, selected):
        self.progress = "正在发送"
        if not self.whatsapp.page or self.whatsapp.page.is_closed():
            raise ValueError("请在专用窗口登录 WhatsApp Web")
        if not self.source.context or not self.source.context.pages:
            raise ValueError("请在专用窗口登录 Morpheus")
        home = self.whatsapp.page
        if not await home.locator("#pane-side").is_visible():
            raise ValueError("请在专用窗口登录 WhatsApp Web")
        person = await self.source.context.new_page()
        detail = await self.source.context.new_page()
        try:
            for pid,tid,expected_phone,expected_stamp,expected_plate in selected:
                if (pid,tid) not in self.preview:
                    continue
                row = self.db.execute("SELECT phone,pickup,plate FROM passenger_notices WHERE passenger=? AND trip=? AND state='ready'", (pid,tid)).fetchone()
                if row != (expected_phone,expected_stamp,expected_plate):
                    continue
                number, stamp, plate = row
                dt = datetime.fromisoformat(stamp)
                if dt <= now():
                    self.record(pid,tid,"expired","接车时间已过")
                    continue
                # Re-read the passenger and their trip association before dispatch.
                await goto(person, ORIGIN + "/v2/passengers/" + pid + "?" + urlencode(project_scope()))
                if await phone(person) != number:
                    self.record(pid,tid,"blocked","手机号或行程已变化，请重新扫描")
                    continue
                await person.get_by_role("button", name="Trips", exact=True).click()
                current = await self.future(person, detail, pid)
                if current.get(tid) != (dt,plate):
                    self.record(pid,tid,"blocked","手机号或行程已变化，请重新扫描")
                    continue
                chat = await self.whatsapp.context.new_page()
                try:
                    await self.dispatch(chat,pid,tid,number,dt,plate)
                finally:
                    await chat.close()
        finally:
            await person.close()
            await detail.close()

    async def dispatch(self, page, pid, tid, number, dt, plate):
        body = message(dt,plate)
        url = WA + "/send?" + urlencode({"phone":number[1:],"text":body})
        clicked = False
        try:
            await page.goto(url, wait_until="domcontentloaded")
            editor = page.locator("#main footer [contenteditable=true][role=textbox]")
            invalid = page.get_by_text(re.compile(r"(phone number.*(invalid|isn.t on WhatsApp|not on WhatsApp)|号码.*(无效|未注册))",re.I))
            await editor.or_(invalid).first.wait_for(timeout=40000)
            if await invalid.is_visible():
                self.record(pid,tid,"failed","WhatsApp 未接受此号码")
                return
            def normalize(text):
                return " ".join(text.split())
            if (urlsplit(page.url).netloc != "web.whatsapp.com" or
                    normalize(await editor.inner_text()) != normalize(body)):
                raise ValueError("无法核对 WhatsApp 草稿，请检查窗口")
            outgoing = page.locator("#main .message-out")
            ids = await outgoing.evaluate_all("els => els.map(e => e.closest('[data-id]')?.dataset.id || e.querySelector('[data-id]')?.dataset.id).filter(Boolean)")
            send = page.locator("#main footer :is(button,[role=button])").filter(has=page.locator('[data-icon="send"],[data-icon="wds-ic-send-filled"]'))
            await send.wait_for(timeout=5000)
            if dt <= now():
                self.record(pid,tid,"expired","接车时间已过")
                return
            with self.db:
                changed = self.db.execute("UPDATE passenger_notices SET state='sending' WHERE passenger=? AND trip=? AND state='ready'",(pid,tid)).rowcount
            if not changed:
                return
            clicked = True
            await send.click(timeout=5000)
            receipt = await page.wait_for_function("""({ids,body}) => {
              const norm = s => s.replace(/\\s+/g,' ').trim();
              for (const e of document.querySelectorAll('#main .message-out')) {
                const id = e.closest('[data-id]')?.dataset.id || e.querySelector('[data-id]')?.dataset.id;
                if (!id || ids.includes(id) || ![...e.querySelectorAll('.selectable-text')].some(t => norm(t.innerText) === norm(body))) continue;
                if (e.querySelector('[data-icon="msg-error"],[data-icon="msg-error-filled"]')) return 'failed';
                if (e.querySelector('[data-icon="msg-dblcheck"],[data-icon="msg-dblcheck-ack"]')) return 'delivered';
                if (e.querySelector('[data-icon="msg-check"]')) return 'sent';
              }
            }""",arg={"ids":ids,"body":body}, timeout=25000)
            state = await receipt.json_value()
            self.record(pid,tid,state,"WhatsApp 显示发送失败" if state=="failed" else "")
        except BrowserError:
            self.record(pid,tid,"unknown" if clicked else "failed",
                        "请核对聊天记录，避免重复发送" if clicked else "发送前无法打开聊天或核对草稿")
        except ValueError:
            self.record(pid,tid,"failed","发送前无法打开聊天或核对草稿")


def install(app):
    from . import swat_api
    from typing import Literal
    from fastapi import Request
    from pydantic import BaseModel, Field

    class Capture(BaseModel):
        passenger: str
        trip: str
        phone: str
        pickup: datetime
        plate: str

    class Snapshot(BaseModel):
        rows: list[Capture]
        scanned: int = Field(ge=0)
        issues: list[dict[str,str]]

    @app.get("/api/morpheus/status")
    async def status(request: Request):
        return request.app.state.workspace.morpheus.status()

    class Scan(BaseModel):
        scope: Literal["all","specific"]
        field: Literal["Employee ID","Name"]
        targets: list[str]

    @app.post("/api/morpheus/browser/open/{site}")
    async def open_site(site: Literal["source","whatsapp"], request: Request):
        tool = request.app.state.workspace.morpheus
        tool.start(tool.open,site)
        return {"ok":True}

    @app.post("/api/morpheus/browser/scan")
    async def browser_scan(body: Scan, request: Request):
        tool = request.app.state.workspace.morpheus
        tool.start(tool.scan,1,0,body.field if body.scope == "specific" else None,body.targets)
        return {"ok":True}

    class BrowserBatch(BaseModel):
        selected: list[tuple[str,str,str,str,str]]

    @app.post("/api/morpheus/browser/send")
    async def browser_send(body: BrowserBatch, request: Request):
        if not all(re.fullmatch(UUID,p) and re.fullmatch(UUID,t) for p,t,*_ in body.selected):
            raise ValueError("请重新扫描 / Scan again")
        tool = request.app.state.workspace.morpheus
        tool.start(tool.send,list(dict.fromkeys(body.selected)))
        return {"ok":True}

    @app.get("/api/morpheus/api/config")
    async def api_config():
        try:
            swat_api.config()
        except ValueError as exc:
            return {"configured":False,"detail":str(exc)}
        return {"configured":True,"detail":"已配置，扫描时验证权限 / Configured; access checked during scan"}

    async def scan_api(tool, body):
        tool.progress = "正在扫描"
        tool.scope = body.scope
        tool.preview.clear()
        tool.issues = []
        tool.scanned = 0
        field = "employee_id" if body.field == "Employee ID" else "name"
        rows,issues,scanned = await swat_api.collect(body.scope,field,body.targets)
        with tool.db:
            for (pid,tid),(number,stamp,plate) in rows.items():
                reason = "缺少完整手机号" if not number else "缺少车牌号" if not plate else ""
                if tool.db.execute("""SELECT 1 FROM passenger_notices WHERE passenger NOT LIKE 'api:%'
                    AND phone=? AND pickup=? AND state IN ('sending','sent','delivered','unknown')""",
                                   (number,stamp)).fetchone():
                    reason = "已有浏览器发送记录，请核对 / Existing browser send record"
                tool.db.execute("""INSERT INTO passenger_notices VALUES(?,?,?,?,?,?,?)
                    ON CONFLICT(passenger,trip) DO UPDATE SET phone=excluded.phone,
                    pickup=excluded.pickup,plate=excluded.plate,state=excluded.state,reason=excluded.reason
                    WHERE passenger_notices.state IN ('ready','blocked','failed','expired')""",
                    (pid,tid,number,stamp,plate,"blocked" if reason else "ready",reason))
        tool.preview,tool.issues,tool.scanned = set(rows),issues,scanned

    @app.post("/api/morpheus/api/scan")
    async def direct_scan(body: Scan,request: Request):
        swat_api.config()
        tool = request.app.state.workspace.morpheus
        tool.start(scan_api,tool,body)
        return {"ok":True}

    @app.post("/api/morpheus/browser/stop")
    @app.post("/api/morpheus/api/stop")
    async def stop_scan(request: Request):
        tool = request.app.state.workspace.morpheus
        if tool.busy() and tool.progress == "正在扫描":
            tool.task.cancel()
            await asyncio.gather(tool.task,return_exceptions=True)
            tool.problem = "扫描已停止，已核对的行程可在预览中查看" if tool.preview else "扫描已停止，本轮未生成通知"
        return {"ok":True}

    @app.post("/api/morpheus/api/claim")
    async def direct_claim(row: Capture,request: Request):
        tool = request.app.state.workspace.morpheus
        key = row.passenger,row.trip
        if tool.busy() or key not in tool.preview or not re.fullmatch(r"api:\d+:\d+",row.trip):
            raise ValueError("请重新扫描 / Scan again")
        fresh,_,_ = await swat_api.collect("all","employee_id",[],only=key)
        stamp = row.pickup.astimezone(SG).isoformat() if row.pickup.tzinfo else ""
        if (key not in tool.preview or tool.busy() or row.pickup.tzinfo is None or row.pickup <= now()
                or not row.phone or not row.plate or fresh.get(key) != (row.phone,stamp,row.plate)):
            with tool.db:
                tool.db.execute("""UPDATE passenger_notices SET state='blocked',reason=? WHERE passenger=?
                    AND trip=? AND state='ready' AND phone=? AND pickup=? AND plate=?""",
                    ("手机号或行程已变化，请重新扫描",*key,row.phone,stamp,row.plate))
            raise ValueError("手机号或行程已变化，请重新扫描")
        with tool.db:
            changed = tool.db.execute("""UPDATE passenger_notices SET state='sending' WHERE passenger=?
                AND trip=? AND state='ready' AND phone=? AND pickup=? AND plate=?""",
                (*key,row.phone,stamp,row.plate)).rowcount
        if not changed:
            raise ValueError("通知已变化 / Notice changed")
        return {"ok":True, "message":message(row.pickup.astimezone(SG),row.plate)}

    @app.post("/api/morpheus/extension/snapshot")
    async def snapshot(body: Snapshot, request: Request):
        tool = request.app.state.workspace.morpheus
        keys = set()
        with tool.db:
            for row in body.rows:
                if not all(re.fullmatch(UUID,x) for x in (row.passenger,row.trip)) or row.pickup.tzinfo is None:
                    raise ValueError("Invalid trip")
                if row.pickup <= now():
                    continue
                number = mobile(row.phone)
                plate = row.plate.strip().upper()
                if not re.fullmatch(r"(?=[A-Z0-9 -]*[A-Z])(?=[A-Z0-9 -]*\d)[A-Z0-9][A-Z0-9 -]{1,13}",plate):
                    plate = ""
                reason = "缺少完整手机号" if not number else "缺少车牌号" if not plate else ""
                key = row.passenger,row.trip
                keys.add(key)
                tool.db.execute("""INSERT INTO passenger_notices VALUES(?,?,?,?,?,?,?)
                    ON CONFLICT(passenger,trip) DO UPDATE SET phone=excluded.phone,
                    pickup=excluded.pickup,plate=excluded.plate,state=excluded.state,reason=excluded.reason
                    WHERE passenger_notices.state IN ('ready','blocked','failed','expired')""",
                    (*key,number,row.pickup.astimezone(SG).isoformat(),plate,"blocked" if reason else "ready",reason))
        tool.preview,tool.scanned,tool.issues = keys,body.scanned,body.issues
        tool.scope = ""
        tool.problem = ""
        return {"ok":True}

    @app.post("/api/morpheus/extension/claim")
    async def claim(row: Capture, request: Request):
        tool = request.app.state.workspace.morpheus
        key = row.passenger,row.trip
        if tool.busy() or row.trip.startswith("api:") or key not in tool.preview or row.pickup.tzinfo is None or row.pickup <= now():
            raise ValueError("请重新扫描 / Scan again")
        with tool.db:
            changed = tool.db.execute("""UPDATE passenger_notices SET state='sending' WHERE passenger=? AND trip=?
                AND state='ready' AND phone=? AND plate=? AND pickup=?""",
                (*key,row.phone,row.plate,row.pickup.astimezone(SG).isoformat())).rowcount
        if not changed:
            raise ValueError("通知已变化 / Notice changed")
        return {"ok":True}

    @app.post("/api/morpheus/extension/result")
    async def result(body: dict, request: Request):
        tool = request.app.state.workspace.morpheus
        state = body["state"]
        reasons = {"sent":"","delivered":"","unknown":"请核对聊天记录，避免重复发送",
                   "failed":"WhatsApp 显示发送失败","expired":"接车时间已过",
                   "blocked":"手机号或行程已变化，请重新扫描"}
        key = body["passenger"],body["trip"]
        if state not in reasons or not tool.db.execute(
                "SELECT 1 FROM passenger_notices WHERE passenger=? AND trip=? AND state='sending'",key).fetchone():
            raise ValueError("Invalid result")
        tool.record(*key,state,reasons[state])
        return {"ok":True}
