"""Read-only summaries for the signed-in Concierge operator on this loopback workspace."""
import asyncio
from collections import Counter, OrderedDict
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from math import ceil
import os
import re
from time import monotonic
from urllib.parse import urlsplit
from uuid import uuid4
from typing import Literal

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from playwright.async_api import Error as BrowserError
from pydantic import BaseModel, Field, model_validator

SG = timezone(timedelta(hours=8))
Environment = Literal["uat", "prod"]
ORIGINS = {
    "uat": ("https://uat-web-admin.pc-uat.lylo.tech", "https://uat-admin.pc-uat.lylo.tech"),
    "prod": ("https://lyloconcierge-admin.lylo.sg", "https://lyloconcierge-admin-api.lylo.sg"),
}
LIST = "/ridehailing/trips/list"
PAGE_SIZE = 100
LABELS = {
    "TRIP_STATUS_COMPLETED": "已完成", "TRIP_STATUS_CANCELLED": "已取消",
    "TRIP_STATUS_PENDING_DRIVER": "待司机", "TRIP_STATUS_DRIVER_ASSIGNED": "已分配司机",
    "TRIP_STATUS_PENDING_POOLING": "待拼车", "TRIP_STATUS_POOLING_IN_PROGRESS": "拼车中",
    "TRIP_STATUS_IN_PROGRESS": "行程中",
}
OPEN = set(LABELS) - {"TRIP_STATUS_COMPLETED", "TRIP_STATUS_CANCELLED"}
router = APIRouter(prefix="/api/trips")


class Filters(BaseModel):
    start: date
    end: date
    swat: bool = True
    project: str = Field("", max_length=256)
    service: str = Field("", max_length=128)
    refresh: bool = False

    @model_validator(mode="after")
    def ordered(self):
        if self.end < self.start:
            raise ValueError("结束日期早于开始日期。")
        return self

    def query(self):
        body = dict(start_date=self.start.isoformat(), end_date=self.end.isoformat(),
                    display_swat_trip=self.swat)
        if self.project:
            body["project_name"] = [self.project]
        if self.service:
            body["service_type_ids"] = [self.service]
        return body


class SessionRequired(Exception):
    pass


class SyncFailed(Exception):
    pass


def parse_time(value):
    # Python 3.9 accepts only three or six fractional digits; Concierge uses RFC3339.
    stamp = re.sub(r"\.(\d+)", lambda m: "." + m.group(1)[:6].ljust(6, "0"), str(value))
    try:
        instant = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        raise SyncFailed("Trips 返回了无法解析的时间。") from None
    return instant if instant.tzinfo else instant.replace(tzinfo=SG)


async def summarize(fetch_page, filters, today):
    trips = {}
    expected = None
    page = 1
    order = "ASC"
    # The Trips service filters the date prefix stored in start_time. Some
    # sources send UTC, others include their local offset. Cover both boundaries.
    query = dict(filters.query(), start_date=(filters.start - timedelta(days=1)).isoformat(),
                 end_date=(filters.end + timedelta(days=1)).isoformat())
    while True:
        data = await fetch_page(dict(query, pageNumber=page, pageSize=PAGE_SIZE,
                                     sort_by="created_at", sort_order=order))
        total = int(data["total"])
        size = int(data.get("pageSize") or PAGE_SIZE)
        rows = data["lists"] or []
        if (not isinstance(rows, list) or total < 0 or not 0 < size <= PAGE_SIZE
                or int(data.get("pageNumber", page)) != page
                or (expected is not None and total != expected)
                or len(rows) != min(size, max(0, total - (page - 1) * size))):
            raise SyncFailed("Trips 分页数量发生变化，请重新刷新。")
        expected = total
        for row in rows:
            ident = str(row.get("id") or "")
            if not ident:
                raise SyncFailed("Trips 返回了缺少 ID 的行程。")
            day = parse_time(row["trip_detail"]["start_time"]).astimezone(SG).date()
            project = row.get("project_name") or "未标注项目"
            status = row.get("trip_status") or "UNKNOWN"
            updated = parse_time(row["updated_at"]) if row.get("updated_at") else datetime.min.replace(tzinfo=SG)
            project_id = row.get("project_id")
            group = project if project_id in (None, "", 0, "0") else str(project_id)
            record = (updated, day, group, project, status)
            if ident not in trips or updated >= trips[ident][0]:
                trips[ident] = record
        if page >= ceil(total / size):
            if page == 1 or len(trips) == total:
                break
            if order == "DESC" or len(trips) > total:
                raise SyncFailed("分页去重数量与后台不一致，请刷新后重试。")
            # Equal creation timestamps can move across offset boundaries. Read
            # in the opposite direction to recover missing IDs before publishing.
            order, page = "DESC", 1
            continue
        page += 1

    counts, backlog, days = Counter(), Counter(), Counter()
    projects, daily_status = {}, {}
    for _, day, project_id, name, status in trips.values():
        if not filters.start <= day <= filters.end:
            continue
        label = LABELS.get(status, "未知状态")
        counts[label] += 1
        days[day.isoformat()] += 1
        daily_status.setdefault(day.isoformat(), Counter())[label] += 1
        bucket = projects.setdefault(project_id, dict(name=name, count=0, statuses=Counter()))
        bucket["count"] += 1
        bucket["statuses"][label] += 1
        if day < today and status in OPEN:
            backlog[label] += 1
    return dict(total=sum(counts.values()), sourceRows=expected, statuses=counts, backlog=backlog,
                daily=sorted(days.items()), dailyStatuses=daily_status, projects=sorted(projects.values(), key=lambda p: -p["count"]))


class TripDashboard:
    def __init__(self, browser, environment="uat"):
        self.web, api_origin = ORIGINS[environment]
        self.api = api_origin + "/api/concierge/admin"
        self.browser = browser
        self.page = None
        self.lock = asyncio.Lock()
        self.cache = OrderedDict()
        self.interval = max(1, int(os.environ.get("LYLO_TRIPS_REFRESH_SECONDS", "300")))

    async def connect(self):
        async with self.lock:
            browser = self.browser
            if not browser.context or not browser.context.pages:
                await browser.open(self.web + "/trip", "chrome")
                self.page = browser.page
            elif not self.page or self.page.is_closed():
                self.page = next((p for p in browser.context.pages if p.url == self.web + "/trip"), None)
                if not self.page:
                    self.page = await browser.context.new_page()
                    await self.page.goto(self.web + "/trip", wait_until="domcontentloaded")
            elif self.page.url.split("?")[0] != self.web + "/trip":
                await self.page.goto(self.web + "/trip", wait_until="domcontentloaded")
            await self.page.bring_to_front()

    async def session(self):
        if not self.page or self.page.is_closed():
            raise SessionRequired()
        # Read only the dedicated profile's signed-in application session on the pinned origin.
        try:
            result = await self.page.evaluate("""origin => {
                if (location.origin !== origin || location.pathname !== '/trip') return null;
                const token = JSON.parse(localStorage.getItem('token-storage'))?.state?.accessToken;
                return token ? [token, sessionStorage.getItem('Business-Id') || '1'] : null;
            }""", self.web)
        except BrowserError:
            result = None
        if not result:
            raise SessionRequired()
        return tuple(result)

    async def request(self, session, path, body=None):
        token, business = session
        headers = {"Authorization": "Bearer " + token, "Tenant-Key": "concierge-admin",
                   "Business-Id": business, "Trace-ID": str(uuid4())}
        client = self.page.context.request
        response = await client.fetch(self.api + path, method="GET" if body is None else "POST",
                                      data=body, headers=headers, max_redirects=0, timeout=60000)
        try:
            if response.status in (401, 403):
                raise SessionRequired()
            if not response.ok:
                raise SyncFailed(f"Trips 接口返回 HTTP {response.status}。")
            result = await response.json()
            if result.get("code") in (7, 16):
                raise SessionRequired()
            if result.get("code", 0) != 0 or "data" not in result:
                raise SyncFailed("Trips 接口未返回成功数据。")
            return result["data"]
        finally:
            await response.dispose()

    async def snapshot(self, filters):
        arrival = monotonic()
        async with self.lock:
            session = await self.session()
            today = datetime.now(SG).date()
            scope = sha256(repr(session).encode()).hexdigest()
            key = (scope, today, filters.start, filters.end, filters.project, filters.service, filters.swat)
            previous = self.cache.get(key)
            if previous and (previous[0] >= arrival or
                             (not filters.refresh and arrival - previous[0] < self.interval)):
                return previous[1]
            try:
                data = await summarize(lambda body: self.request(session, LIST, body), filters, today)
                data.update(updated=datetime.now(SG).isoformat(timespec="seconds"), stale=False)
            except SessionRequired:
                self.cache.clear()
                raise
            except (SyncFailed, BrowserError, TypeError, ValueError, KeyError, AttributeError) as exc:
                if session != await self.session():
                    raise SessionRequired()
                if previous:
                    return dict(previous[1], stale=True)
                if isinstance(exc, SyncFailed):
                    raise
                raise SyncFailed("首次同步未完成，请检查网络和 Trips 查询结果后重试。") from None
            if session != await self.session():
                raise SessionRequired()
            self.cache[key] = (monotonic(), data)
            self.cache.move_to_end(key)
            if len(self.cache) > 48:
                self.cache.popitem(last=False)
            return data


@router.post("/connect")
async def connect(request: Request, env: Environment = "uat"):
    ws = request.app.state.workspace
    async with ws.lock:
        await ws.trips[env].connect()
    return {"ok": True}


@router.get("/config")
async def config(request: Request):
    return {"interval": request.app.state.workspace.trips["uat"].interval, "environment": "UAT"}


@router.get("/services")
async def services(request: Request, env: Environment = "uat"):
    dash = request.app.state.workspace.trips[env]
    session = await dash.session()
    data = await dash.request(session, "/ridehailing/service-types/full-list-configs")
    if session != await dash.session():
        raise SessionRequired()
    return [{"id": x["value"], "name": x["label"]} for x in data.get("service_types") or []]


@router.post("/summary")
async def summary(request: Request, filters: Filters, env: Environment = "uat"):
    return await request.app.state.workspace.trips[env].snapshot(filters)


def install(app):
    app.include_router(router)

    @app.exception_handler(SessionRequired)
    async def unauthorized(request, exc):
        return JSONResponse({"error": "请在工作台专用窗口登录所选环境，确认可以查看 Trips，再刷新。"}, 401)

    @app.exception_handler(SyncFailed)
    async def sync_error(request, exc):
        return JSONResponse({"error": str(exc)}, 502)
