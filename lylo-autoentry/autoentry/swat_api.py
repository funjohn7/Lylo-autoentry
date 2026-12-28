"""Server-side, read-only SWAT Integration API adapter for a single organisation."""
from datetime import datetime
import os
import re
from urllib.parse import urljoin, urlsplit

import httpx

from .morpheus import SG, mobile, now

SETTINGS = ("BASE_URL", "USERNAME", "PASSWORD", "PROJECT_ID", "ORGANIZATION_CODE", "PASSENGER_JOIN_FIELD")
SCHEMA_ERROR = "SWAT 返回结构与接口定义不符 / Unexpected SWAT response"


def config():
    values = {key: os.getenv("SWAT_" + key, "") for key in SETTINGS}
    missing = ["SWAT_" + k for k, v in values.items() if not v]
    if missing:
        raise ValueError("缺少配置 / Missing configuration: " + ", ".join(missing))
    url = urlsplit(values["BASE_URL"])
    if url.scheme != "https" or not url.hostname or url.username or url.password or url.path.strip("/") or url.query or url.fragment:
        raise ValueError("SWAT_BASE_URL 需要 HTTPS API 域名 / HTTPS API origin required")
    if not re.fullmatch(r"[1-9]\d*", values["PROJECT_ID"]):
        raise ValueError("SWAT_PROJECT_ID 需要 Integration API 数字 ID / Numeric API project ID required")
    if values["PASSENGER_JOIN_FIELD"] not in {"id","user","username","employee_id"}:
        raise ValueError("请核对 passenger 与 booking.customer_id 的关联字段 / Invalid passenger join field")
    return values


def timestamp(value):
    try:
        dt = datetime.fromisoformat(str(value).replace("Z","+00:00"))
        if dt.tzinfo is not None:
            return dt.astimezone(SG)
    except ValueError:
        pass
    raise ValueError("SWAT 时间缺少时区或无效 / Invalid SWAT timestamp")


def ref(value, kind, ident):
    return str(value).rstrip("/") in {str(ident), f"/api/v2/{kind}/{ident}"}


def unique_id(row):
    ident = row.get("id")
    if not str(ident).isdigit():
        raise ValueError(SCHEMA_ERROR)
    return str(ident)


class Client:
    def __init__(self, http, cfg):
        self.http = http
        self.origin = cfg["BASE_URL"].rstrip("/")
        self.project = cfg["PROJECT_ID"]
        self.org = cfg["ORGANIZATION_CODE"]
        self.join = cfg["PASSENGER_JOIN_FIELD"]

    async def objects(self, path, params=None, *, paged=True):
        url = self.origin + path
        visited, ids = set(), set()
        total = None
        while url:
            request = self.http.build_request("GET",url,params=params)
            key = str(request.url)
            if key in visited:
                raise ValueError("SWAT 重复分页 / Repeated page")
            visited.add(key)
            try:
                response = await self.http.send(request, follow_redirects=False)
            except httpx.RequestError:
                raise ValueError("SWAT API 连接失败 / SWAT connection failed") from None
            if response.status_code != 200:
                raise ValueError(f"SWAT API HTTP {response.status_code}")
            try:
                body = response.json()
            except ValueError:
                raise ValueError(SCHEMA_ERROR) from None
            if isinstance(body,dict) and path == "/api/v2/vehicle" and isinstance(body.get("objects"),dict):
                body["objects"] = [body["objects"]]
            if not isinstance(body,dict) or not isinstance(body.get("objects"),list):
                raise ValueError(SCHEMA_ERROR)
            meta = body.get("meta",{})
            if not isinstance(meta,dict) or (paged and not {"next","total_count"} <= meta.keys()):
                raise ValueError(SCHEMA_ERROR)
            if "total_count" in meta:
                if total is not None and meta["total_count"] != total:
                    raise ValueError("SWAT 分页总数已变化 / Page total changed")
                total = meta["total_count"]
            for row in body["objects"]:
                if not isinstance(row,dict):
                    raise ValueError(SCHEMA_ERROR)
                ident = unique_id(row)
                if ident in ids:
                    raise ValueError("SWAT 分页记录重复 / Duplicate record")
                ids.add(ident)
                yield row
            nxt = meta.get("next")
            if not nxt:
                if meta.get("has_more") or (total is not None and len(ids) != total):
                    raise ValueError("SWAT 分页不完整 / Incomplete result")
                return
            url = urljoin(key,nxt)
            dest = urlsplit(url)
            if (dest.scheme, dest.netloc, dest.path.rstrip("/")) != ("https",urlsplit(self.origin).netloc,path.rstrip("/")):
                raise ValueError("SWAT 分页地址异常 / Unexpected pagination URL")
            params = None

    async def passengers(self, scope, field, targets):
        by_join, found, selected = {}, {}, {}
        wanted = {s.strip().casefold() for s in targets if s.strip()}
        if scope == "specific" and not wanted:
            raise ValueError("请先输入指定乘客名单")
        async for p in self.objects("/api/v2/passenger",{"project":self.project,"organization_code":self.org}):
            if not ref(p.get("project"),"project",self.project) or p.get("organization_code") != self.org:
                raise ValueError("SWAT 项目或组织不匹配 / Passenger scope mismatch")
            pid = unique_id(p)
            match = str(p.get(field) or "").strip().casefold()
            join = str(p.get(self.join) or "").strip()
            if join in by_join or not join:
                raise ValueError("乘客关联字段为空或重复 / Missing or ambiguous passenger identifier")
            by_join[join] = pid
            if scope == "all" or match in wanted:
                if scope == "specific" and match in found:
                    raise ValueError("指定乘客不唯一 / Ambiguous passenger selection")
                found[match] = pid
                selected[pid] = mobile(str(p.get("phone") or ""))
        if scope == "specific" and wanted - found.keys():
            raise ValueError("未找到指定乘客 / Passenger not found")
        return by_join, selected

    async def assignments(self, sim):
        plates = {}
        async for v in self.objects("/api/v2/vehicle",{"project":self.project,"simulation":sim}):
            if not ref(v.get("project_id"),"project",self.project) or not ref(v.get("simulation_id"),"simulation",sim):
                raise ValueError("车辆范围不匹配 / Vehicle scope mismatch")
            vid = unique_id(v)
            plate = str(v.get("registration_number") or "").strip().upper()
            async for n in self.objects(f"/api/v2/vehicle/{vid}/assigned_nodes",paged=False):
                if n.get("node_type") != "pickup" or n.get("cancelled_at_ts") or n.get("completed_service_at"):
                    continue
                if not ref(n.get("simulation"),"simulation",sim) or not ref(n.get("assigned_vehicle"),"vehicle",vid):
                    raise ValueError("接车点车辆或班次不匹配 / Pickup assignment mismatch")
                uid = n.get("booking_uid")
                if not uid or uid in plates:
                    raise ValueError("接车点关联不唯一 / Ambiguous pickup assignment")
                plates[uid] = plate
        return plates

    async def collect(self, scope, field, targets, only=None):
        by_join, passengers = await self.passengers(scope,field,targets)
        rows, issues = {}, []
        async for sim in self.objects("/api/v2/simulation",{"project":self.project}):
            sid = unique_id(sim)
            if not ref(sim.get("project"),"project",self.project):
                raise ValueError("班次项目不匹配 / Simulation project mismatch")
            if only and only[1].split(":")[1] != sid:
                continue
            if sim.get("simulation_mode") == "template" or (sim.get("end_time") and timestamp(sim["end_time"]) <= now()):
                continue
            plates = None
            async for b in self.objects("/api/v2/booking",{"simulation":sid}):
                if not ref(b.get("project"),"project",self.project) or not ref(b.get("simulation"),"simulation",sid):
                    raise ValueError("行程范围不匹配 / Booking scope mismatch")
                if b.get("state") not in {"assigned","sent_offer"} or b.get("actual_pickup_time") or b.get("cancellation_time"):
                    continue
                trip = f"api:{sid}:{unique_id(b)}"
                if only and only[1] != trip:
                    continue
                pid = by_join.get(str(b.get("customer_id") or "").strip())
                if pid is None:
                    issues.append(dict(trip=trip,reason="无法关联乘客 / Unmatched passenger"))
                    continue
                key = f"api:{self.project}:{pid}", trip
                if pid not in passengers or (only and key != only):
                    continue
                if not b.get("planned_pickup_time"):
                    issues.append(dict(trip=trip,reason="缺少计划接车时间 / Missing planned pickup"))
                    continue
                pickup = timestamp(b["planned_pickup_time"])
                if pickup <= now():
                    continue
                if plates is None:
                    plates = await self.assignments(sid)
                plate = plates.get(b.get("uid"),"")
                if not re.fullmatch(r"(?=[A-Z0-9 -]*\d)(?=[A-Z0-9 -]*[A-Z])[A-Z0-9][A-Z0-9 -]{1,13}",plate):
                    plate = ""
                rows[key] = (passengers[pid],pickup.isoformat(),plate)
        return rows,issues,len(passengers)


async def collect(scope,field,targets,only=None):
    cfg = config()
    async with httpx.AsyncClient(auth=(cfg["USERNAME"],cfg["PASSWORD"]),timeout=25,
                                 headers={"Accept":"application/json"}) as http:
        return await Client(http,cfg).collect(scope,field,targets,only)
