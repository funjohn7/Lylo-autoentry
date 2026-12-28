"""Single-user loopback HTTP interface for the collection and review workflow."""
import asyncio
from collections import Counter
from contextlib import asynccontextmanager
from hashlib import sha256
from pathlib import Path
from secrets import token_urlsafe
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError

from . import data_entry, excel, quick, trips, morpheus
from .browser import Browser
from .config import Config, Preview, defaults, map_rows
from .jobs import Jobs
from .storage import Store

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "demo" / "orders.xlsx"
MAX_UPLOAD = 25 * 1024 * 1024


def error(message, code=400):
    return JSONResponse({"error": message}, status_code=code)


def check_archive(path):
    try:
        with ZipFile(path) as archive:
            if any(n.lower().endswith("vbaproject.bin") for n in archive.namelist()):
                raise ValueError("请使用不含宏的 .xlsx 文件。")
    except BadZipFile:
        raise ValueError("工作簿损坏、加密或格式不符，请另存为普通 .xlsx。") from None


class Workspace:
    def __init__(self, root, headless):
        root.mkdir(parents=True, exist_ok=True)
        self.outputs = root / "outputs"
        self.outputs.mkdir(exist_ok=True)
        self.temp = TemporaryDirectory(prefix="lylo-")
        self.store = Store(root / "history.sqlite3")
        self.morpheus = morpheus.Morpheus(root, headless, self.store.db)
        self.jobs = Jobs(Browser(root / "browser", headless=headless), self.store)
        self.trips = {env: trips.TripDashboard(self.jobs.browser, env) for env in trips.ORIGINS}
        self.lock = asyncio.Lock()
        self.downloads = {}
        self.tables = []
        self.capture = None
        self.preview = None
        self.path = SAMPLE
        self.book = dict(excel.inspect_book(SAMPLE), id=token_urlsafe(), name=SAMPLE.name)

    def require_book(self, ident):
        if ident != self.book["id"]:
            raise ValueError("工作簿已切换，请刷新后重新选择。")

    async def select(self, request):
        if request.headers.get("content-type", "").startswith("multipart/form-data"):
            async with request.form() as form:
                upload = form.get("file")
                name = getattr(upload, "filename", "") or ""
                if not name.lower().endswith(".xlsx"):
                    raise ValueError("请选择 .xlsx 文件。")
                data = await upload.read(MAX_UPLOAD + 1)
                if len(data) > MAX_UPLOAD:
                    raise ValueError("工作簿超过 25 MB，请拆分。")
                path = Path(self.temp.name) / (token_urlsafe() + ".xlsx")
                path.write_bytes(data)
                check_archive(path)
                sheet, header = "", 0
        else:
            body = await request.json()
            sheet, header = body.get("sheet", ""), int(body.get("header") or 0)
            if body.get("id"):
                self.require_book(body["id"])
                path, name = self.path, self.book["name"]
            else:
                path, name = SAMPLE, SAMPLE.name
        try:
            info = await asyncio.to_thread(excel.inspect_book, path, sheet, header)
        except ValueError as exc:
            if path == self.path or sheet or header:
                raise
            sheets = await asyncio.to_thread(excel.list_sheets, path)
            if not sheets:
                raise
            info = dict(sheets=sheets, sheet=sheets[0], header=0, columns=[], warning=str(exc))
        self.path = path
        self.book = dict(info, id=token_urlsafe(), name=name)
        self.preview = None
        return self.book

    async def review(self, payload):
        self.require_book(payload.id)
        self.preview = None
        if self.jobs.state != "done" or payload.job != self.jobs.job:
            raise ValueError("采集尚未完成或任务已更换，请重新核对。")
        cfg = payload.config
        source_keys = ("url", "channel", "row", "detail", "next", "fields")
        if any(getattr(cfg, key) != getattr(self.jobs.config, key) for key in source_keys):
            raise ValueError("网站或采集字段已切换，请使用原配置或重新采集后再预览。")
        if (cfg.sheet, cfg.header) != (self.book["sheet"], self.book["header"]):
            raise ValueError("请先读取所选工作表和表头。")
        if payload.rows is None:
            rows = map_rows(self.jobs.rows, cfg.rules)
        else:
            rows = [row.model_dump() for row in payload.rows]
            if len(rows) != len(self.jobs.rows):
                raise ValueError("记录数已变化，请重新生成预览。")
        args = (cfg.sheet, cfg.header, cfg.key, [r.model_dump() for r in cfg.rules], rows)
        digest = sha256(self.path.read_bytes()).digest()
        checked = await asyncio.to_thread(excel.validate, self.path, *args)
        for item, original in zip(checked, rows):
            item["skip"] = original["skip"]
        counts = Counter(item["status"] for item in checked)
        self.jobs.log(f"校验 {len(rows)} 条，可写入 {counts['ready']}，重复 {counts['duplicate']}，"
                      f"异常 {counts['invalid']}，手动跳过 {counts['skip']}。")
        token = token_urlsafe()
        self.jobs.config = cfg
        self.preview = (token, digest, args, counts)
        return dict(token=token, rows=checked)

    def link(self, path):
        key = token_urlsafe()
        self.downloads[key] = Path(path)
        return "/download/" + key

    async def write(self, token):
        if not self.preview or token != self.preview[0]:
            raise ValueError("预览已失效或已经写入，请重新校验。")
        _, digest, args, counts = self.preview
        self.preview = None
        if not counts["ready"]:
            raise ValueError("没有可写入的订单。")
        data = self.path.read_bytes()
        if sha256(data).digest() != digest:
            raise ValueError("工作簿在预览后发生变化，请重新选择文件并校验。")
        # Validate and back up the exact bytes just checked, even if an output
        # from the previous run is being edited in another application.
        snapshot = Path(self.temp.name) / "confirmed.xlsx"
        snapshot.write_bytes(data)
        result = await asyncio.to_thread(excel.write_copy, snapshot, self.outputs, *args)
        self.path = Path(result["output"])
        self.book = dict(self.book, name=self.path.name)
        written = result["written"]
        self.jobs.log(f"副本写入 {written} 条，重复 {counts['duplicate']}，异常 {counts['invalid']}，"
                      f"手动跳过 {counts['skip']}。文件 {self.path.name}")
        return dict(written=written, backup=self.link(result["backup"]), output=self.link(self.path),
                    inputHash=digest.hex(),
                    folder=str(self.outputs), book=self.book)


def create_app(root, headless=False):
    @asynccontextmanager
    async def lifespan(app):
        workspace = Workspace(root, headless)
        app.state.workspace = workspace
        try:
            yield
        finally:
            await workspace.morpheus.close()
            await workspace.jobs.close()
            workspace.store.db.close()
            workspace.temp.cleanup()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    app.include_router(data_entry.router)
    trips.install(app)
    morpheus.install(app)

    @app.middleware("http")
    async def local_only(request, call_next):
        host = request.headers.get("host", "")
        origin = request.headers.get("origin")
        if host.split(":")[0] not in ("127.0.0.1", "localhost") or (origin and origin != "http://" + host):
            return error("仅允许本机同源请求。", 403)
        if request.url.path.startswith("/api/") and request.headers.get("x-autoentry") != "1":
            return error("请通过本地工作台操作。", 403)
        try:
            response = await call_next(request)
        except (ValidationError, KeyError, TypeError):
            return error("请检查配置、网址、字段和数值范围。")
        except ValueError as exc:
            return error(str(exc))
        except PermissionError:
            return error("文件被占用或目录不可写，请关闭工作簿并检查权限。")
        except Exception:
            return error("操作失败，请检查文件格式、可用磁盘空间和配置后重试。", 500)
        inline = " 'unsafe-inline'" if request.url.path == "/demo/index.html" else ""
        response.headers.update({
            "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer", "Cross-Origin-Resource-Policy": "same-origin",
            "Content-Security-Policy": f"default-src 'self'{inline}; object-src 'none'; "
                                       "frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
        })
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request, exc):
        return error("请求字段不完整或格式错误，请检查网址、映射和数值范围。")

    @app.get("/")
    async def home():
        return FileResponse(ROOT / "static" / "index.html")

    app.mount("/static", StaticFiles(directory=ROOT / "static"))
    app.mount("/demo", StaticFiles(directory=ROOT / "demo"))

    @app.get("/api/init")
    async def init(request: Request):
        ws = app.state.workspace
        return dict(config=defaults(str(request.base_url) + "demo/index.html"), active=ws.jobs.config,
                    book=ws.book,
                    templates=ws.store.names(), logs=ws.store.recent())

    @app.get("/api/status")
    async def status(since: str = ""):
        current = app.state.workspace.jobs.status()
        if current["state"] == "done" and since == current["job"]:
            del current["rows"]
        return current

    @app.post("/api/open")
    @app.post("/api/start")
    async def start(request: Request, body: dict):
        ws = app.state.workspace
        async with ws.lock:
            ws.jobs.start(Config.model_validate(body["config"]), request.url.path == "/api/open")
            ws.preview = None
        return {"ok": True}

    @app.post("/api/control")
    async def control(body: dict):
        app.state.workspace.jobs.control(body["action"])
        return {"ok": True}

    @app.post("/api/book")
    async def book(request: Request):
        ws = app.state.workspace
        async with ws.lock:
            return await ws.select(request)

    @app.post("/api/preview")
    async def preview(body: Preview):
        ws = app.state.workspace
        async with ws.lock:
            return await ws.review(body)

    @app.post("/api/write")
    async def write(body: dict):
        ws = app.state.workspace
        async with ws.lock:
            try:
                return await ws.write(body["token"])
            except Exception:
                ws.jobs.log("写入未完成，请检查预览、工作簿和输出目录。")
                raise

    @app.get("/download/{key}")
    async def download(key: str):
        path = app.state.workspace.downloads.get(key)
        if not path or not path.is_file():
            return error("文件已移动或下载链接已失效。", 404)
        return FileResponse(path, filename=path.name)

    @app.post("/api/tables")
    async def tables():
        ws = app.state.workspace
        async with ws.lock:
            browser = ws.jobs.browser
            page = browser.page
            if not page or page.is_closed():
                raise ValueError("请先打开浏览器并进入有表格的网页。")
            if ws.jobs.state in ("opening", "running", "paused"):
                raise ValueError("请等采集结束后再识别。")
            browser._same_site(page.url)
            ws.tables = await page.evaluate(quick.READ_TABLES)
            if not ws.tables:
                raise ValueError("没有找到可见 HTML 表格。请确认已登录、表格已加载且位于原标签页。")
            ws.capture = token_urlsafe()
            return dict(tables=ws.tables, capture=ws.capture, job=ws.jobs.job, book=ws.book)

    @app.post("/api/quick")
    async def transfer(body: dict):
        ws = app.state.workspace
        async with ws.lock:
            ws.require_book(body["id"])
            if not ws.capture or body["capture"] != ws.capture or body["job"] != ws.jobs.job:
                raise ValueError("选区已过期，请重新识别。")
            table = ws.tables[body["table"]]
            rows = quick.selection(table, body["mode"], body["index"], body["header"])
            output, backup, area, sheets, input_hash = await asyncio.to_thread(
                quick.export, ws.path, ws.outputs, rows, body["header"], body["target"], body["column"])
            ws.preview = None
            ws.path = output
            ws.book = dict(ws.book, id=token_urlsafe(), name=output.name, sheets=sheets)
            ws.store.log("网页选区已写入副本 " + output.name)
            return dict(book=ws.book, area=area, output=ws.link(output), backup=ws.link(backup),
                        inputHash=input_hash,
                        folder=str(ws.outputs))

    @app.post("/api/template")
    async def template(body: dict):
        config = Config.model_validate(body["config"]).model_dump() if body["action"] == "save" else None
        return app.state.workspace.store.template(body["action"], body["name"].strip(), config)

    return app
