"""Exercise the actual Chinese UI, separate collector browser and downloaded files."""
import asyncio
from io import BytesIO
import os
from pathlib import Path
import socket
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock

from openpyxl import load_workbook
from playwright.async_api import async_playwright, expect
import uvicorn

from autoentry.server import SAMPLE, create_app


class Workflow(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        headed = os.environ.get("AUTOENTRY_TEST_HEADED") == "1"
        self.app = create_app(self.root, headless=not headed)
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.addCleanup(self.sock.close)
        self.url = f"http://127.0.0.1:{self.sock.getsockname()[1]}"
        self.server = uvicorn.Server(uvicorn.Config(self.app, log_level="error", access_log=False))
        task = asyncio.create_task(self.server.serve(sockets=[self.sock]))

        async def shutdown():
            self.server.should_exit = True
            await task

        self.addAsyncCleanup(shutdown)
        while not self.server.started:
            if task.done():
                await task
                self.fail("Local HTTP service failed to start")
            await asyncio.sleep(.02)
        self.ws = self.app.state.workspace
        playwright = await async_playwright().start()
        self.addAsyncCleanup(playwright.stop)
        self.channel = os.environ.get("AUTOENTRY_TEST_CHANNEL", "chrome")
        browser = await playwright.chromium.launch(channel=self.channel, headless=not headed)
        self.addAsyncCleanup(browser.close)
        self.page = await browser.new_page(viewport={"width": 1440, "height": 960})
        self.page.set_default_timeout(10000)
        self.errors = []
        self.page.on("pageerror", lambda exc: self.errors.append(str(exc)))
        self.headers = {"X-AutoEntry": "1"}

    async def post(self, endpoint, body):
        return await self.page.request.post(self.url + "/api/" + endpoint,
                                            headers=self.headers, data=body)

    async def test_trips_stale_snapshot_and_empty_state(self):
        from autoentry.trips import SyncFailed

        dash = self.ws.trips["uat"]
        dash.session = AsyncMock(return_value=("operator", "1"))
        async def upstream(session, path, body=None):
            if body is None:
                return {"service_types": []}
            if body.get("project_name"):
                return {"total": 0, "lists": []}
            if failed:
                raise SyncFailed("分页中断")
            return {"total": 1, "lists": [{"id": "123", "project_name": "验证项目",
                    "trip_status": "TRIP_STATUS_COMPLETED",
                    "trip_detail": {"start_time": body["end_date"] + "T00:00:00+14:00"}}]}
        dash.request = upstream
        failed = False
        await self.page.goto(self.url + "/?env=uat#trips")
        total = self.page.locator("#tripTotal")
        status = self.page.locator("#tripMessage")
        await expect(total).to_have_text("1")
        await expect(status).to_contain_text("最后成功")
        initial = await status.inner_text()
        failed = True
        await self.page.get_by_role("button", name="刷新数据").click()
        await expect(status).to_contain_text("数据可能过期")
        self.assertIn(initial, await status.inner_text())
        await expect(total).to_have_text("1")
        await self.page.locator("#tripProject").fill("空项目")
        await self.page.locator("#tripProject").press("Enter")
        await expect(total).to_have_text("0")
        await expect(self.page.locator("#tripCompleted")).to_have_text("—")
        await expect(status).to_contain_text("无行程")
        self.assertEqual(self.errors, [])

    async def test_local_access_and_templates(self):
        api = self.page.request
        self.assertEqual((await api.get(self.url + "/api/init")).status, 403)
        foreign = dict(self.headers, Origin="https://example.org")
        self.assertEqual((await api.get(self.url + "/api/init", headers=foreign)).status, 403)
        init = await (await api.get(self.url + "/api/init", headers=self.headers)).json()
        body = dict(name="接送订单", action="save", config=init["config"])
        self.assertTrue((await self.post("template", body)).ok)
        body["action"] = "load"
        loaded = await (await self.post("template", body)).json()
        self.assertEqual(loaded["config"], init["config"])
        body["action"] = "delete"
        self.assertEqual((await (await self.post("template", body)).json())["templates"], [])
        body.update(action="save", config=dict(init["config"], url="file:///private"))
        self.assertEqual((await self.post("template", body)).status, 400)

    async def test_gui_import(self):
        page = self.page
        original = SAMPLE.read_bytes()
        await page.goto(self.url)
        await expect(page.locator("#url")).to_have_value(self.url + "/demo/index.html")
        await page.select_option("#channel", self.channel)
        await page.click("#openBrowser")
        await expect(page.locator("#state")).to_have_text("已连接", timeout=20000)
        # Stand in for the operator at the separate, credential-free login screen.
        await self.ws.jobs.browser.page.click("#login")
        await page.click("#start")
        await expect(page.locator("#state")).to_have_text("采集完成", timeout=45000)
        await expect(page.locator("#total")).to_have_text("6")
        await page.click("#nav-map")
        async with page.expect_response("**/api/book"):
            await page.set_input_files("#upload", str(SAMPLE))
        await expect(page.locator("#header")).to_have_value("3")
        await page.click("#preview")
        await expect(page.locator("#ready")).to_have_text("3")
        await expect(page.locator("#duplicate")).to_have_text("2")
        await expect(page.locator("#invalid")).to_have_text("1")
        await page.select_option("#filter", "invalid")
        await page.locator('#reviewTable tbody input[data-column="Customer Name"]').fill("模拟乘客戊")
        await expect(page.locator("#write")).to_be_disabled()
        await page.click("#validate")
        await expect(page.locator("#ready")).to_have_text("4")
        await page.select_option("#filter", "")
        token = self.ws.preview[0]
        page.once("dialog", lambda dialog: dialog.accept())
        await page.click("#write")
        await expect(page.locator("#output")).to_be_visible()
        self.assertEqual((await self.post("write", {"token": token})).status, 400)
        for link in ("output", "backup"):
            async with page.expect_download() as pending:
                await page.click("#" + link)
            await (await pending.value).save_as(self.root / (link + ".xlsx"))
        self.assertEqual((self.root / "backup.xlsx").read_bytes(), original)
        self.assertEqual(SAMPLE.read_bytes(), original)
        workbook = load_workbook(self.root / "output.xlsx")
        orders = workbook["Orders"]
        self.assertEqual([orders[f"A{i}"].value for i in range(4, 9)],
                         [f"LY-{i}" for i in range(1001, 1006)])
        self.assertEqual(orders["C8"].value, "模拟乘客戊")
        self.assertEqual(orders["D5"].value, "+6500000002")
        self.assertEqual(orders["I5"].value, "DE102")
        self.assertEqual(orders["J5"].value, 3)
        self.assertEqual(workbook["Summary"]["B3"].value, "=COUNTA(Orders!A4:A10000)")
        self.assertEqual(len(list(self.ws.outputs.glob("*.xlsx"))), 2)
        logs = str(self.ws.store.recent())
        self.assertNotIn("模拟乘客", logs)
        self.assertNotIn("6500000002", logs)
        self.assertIn("副本写入 4 条", logs)
        # The active workbook advances, so generating a fresh preview cannot append again.
        await page.click("#nav-map")
        await page.click("#preview")
        await expect(page.locator("#ready")).to_have_text("0")
        await expect(page.locator("#duplicate")).to_have_text("6")
        self.assertEqual(self.errors, [])

    async def wait_state(self, expected):
        for _ in range(200):
            if self.ws.jobs.state == expected:
                return
            if self.ws.jobs.state == "error":
                self.fail(self.ws.jobs.message)
            await asyncio.sleep(.05)
        self.fail(f"Expected {expected}, got {self.ws.jobs.state}")

    async def test_stop_retry_single_order_and_concurrent_confirmation(self):
        init = await (await self.page.request.get(self.url + "/api/init", headers=self.headers)).json()
        config = dict(init["config"], channel=self.channel, max_rows=2, delay_ms=10)
        config["rules"] = [
            dict(column="Booking ID", source="Booking ID"),
            dict(column="Customer Name", source="Customer Name"),
            dict(column="Remarks", fixed="固定值"),
            dict(column="Vehicle Type", default="默认值"),
        ]
        await self.post("open", {"config": config})
        await self.wait_state("connected")
        await self.post("start", {"config": config})
        await self.wait_state("paused")
        await self.post("control", {"action": "stop"})
        await self.wait_state("stopped")
        await self.post("start", {"config": config})
        await self.wait_state("paused")
        await self.ws.jobs.browser.page.click("#login")
        await self.post("control", {"action": "resume"})
        await self.wait_state("done")
        request = dict(id=init["book"]["id"], job=self.ws.jobs.job, config=config)
        first = await (await self.post("preview", request)).json()
        latest = await (await self.post("preview", request)).json()
        self.assertEqual((await self.post("write", {"token": first["token"]})).status, 400)
        confirmations = await asyncio.gather(*[
            self.post("write", {"token": latest["token"]}) for _ in range(2)
        ])
        self.assertEqual(sorted(r.status for r in confirmations), [200, 400])
        result = load_workbook(self.ws.path)["Orders"]
        self.assertEqual(result.max_row, 5)
        self.assertEqual(result["M5"].value, "固定值")
        self.assertEqual(result["K5"].value, "默认值")
        self.assertEqual(len(list(self.ws.outputs.glob("*.xlsx"))), 2)

    async def test_connected_workbook_write_back(self):
        page = self.page
        # The picker is supplied by the test. The handle and writable stream are
        # real browser APIs using origin-private storage instead of an OS dialog.
        await page.add_init_script("""
            window.showOpenFilePicker = async () => [{
              name: 'ops.xlsx',
              getFile: async () => new File([await testBook.getFile()], 'ops.xlsx'),
              requestPermission: async () => 'granted',
              createWritable: options => testBook.createWritable(options)
            }];
        """)
        await page.goto(self.url)
        await expect(page.locator("#url")).to_have_value(self.url + "/demo/index.html")
        await page.evaluate("""async () => {
            const root = await navigator.storage.getDirectory();
            window.testBook = await root.getFileHandle('ops.xlsx', {create:true});
            const stream = await testBook.createWritable();
            const response = await fetch('/demo/orders.xlsx');
            await stream.write(await response.blob());
            await stream.close();
        }""")
        await page.click("#nav-map")
        await page.click("#connectBook")
        await expect(page.locator("#filename")).to_have_text("ops.xlsx")
        await page.click("#nav-collect")
        await page.select_option("#channel", self.channel)
        await page.click("#openBrowser")
        await self.wait_state("connected")
        site = self.ws.jobs.browser.page
        await site.click("#login")
        await site.wait_for_selector("tr.order")
        await page.click("#scan")
        await page.locator('#grid [data-i="2"][data-j="1"]').click()
        await page.click("#transfer")
        await expect(page.locator("#area")).to_contain_text("原文件已写入")
        await page.click("#start")
        await expect(page.locator("#state")).to_have_text("采集完成", timeout=45000)
        await page.click("#nav-map")
        await page.click("#preview")
        await expect(page.locator("#ready")).to_have_text("3")
        page.once("dialog", lambda dialog: dialog.accept())
        await page.click("#write")
        await expect(page.locator("#resultTitle")).to_have_text("已向「ops.xlsx」追加 3 条订单")
        workbook_bytes = await page.evaluate("""async () =>
          Array.from(new Uint8Array(await (await testBook.getFile()).arrayBuffer()))
        """)
        workbook = load_workbook(BytesIO(bytes(workbook_bytes)))
        self.assertEqual(workbook["网页摘录"]["A2"].value, "LY-1002")
        self.assertEqual([workbook["Orders"][f"A{i}"].value for i in range(4, 8)],
                         [f"LY-{i}" for i in range(1001, 1005)])
        self.assertTrue(any(path.read_bytes() == SAMPLE.read_bytes()
                            for path in self.ws.outputs.glob("*_backup.xlsx")))
        await page.click("#nav-map")
        await page.click("#preview")
        await expect(page.locator("#ready")).to_have_text("0")

        await page.click("#nav-collect")
        await page.click("#scan")
        await page.locator('#grid [data-i="2"][data-j="1"]').click()
        await page.evaluate("""async () => {
            const stream = await testBook.createWritable();
            await stream.write('updated in another app');
            await stream.close();
        }""")
        await page.click("#transfer")
        await expect(page.locator("#notice")).to_contain_text("本地工作簿已更新")
        self.assertEqual(await page.evaluate("async () => (await testBook.getFile()).text()"),
                         "updated in another app")
        self.assertEqual(len(list(self.ws.outputs.glob("*.xlsx"))), 4)
        self.assertEqual(self.errors, [])

    async def test_quick_row_and_column(self):
        page = self.page
        frames = os.environ.get("AUTOENTRY_DEMO_DIR")

        async def capture(name, tab=page):
            if frames:
                await tab.bring_to_front()
                await tab.wait_for_timeout(350)
                await tab.screenshot(path=str(Path(frames) / (name + ".png")))

        await page.goto(self.url)
        await expect(page.locator("#url")).to_have_value(self.url + "/demo/index.html")
        await page.select_option("#channel", self.channel)
        await page.click("#openBrowser")
        await self.wait_state("connected")
        site = self.ws.jobs.browser.page
        await site.set_viewport_size({"width": 1440, "height": 960})
        await site.click("#login")
        await site.wait_for_selector("tr.order")
        await capture("01", site)
        await page.bring_to_front()
        await page.click("#scan")
        await page.locator('#grid [data-i="2"][data-j="1"]').click()
        await capture("02")
        await page.click("#transfer")
        await expect(page.locator("#area")).to_contain_text("A1:E2")
        await capture("03")
        await page.click("#colMode")
        await page.locator('#grid [data-i="1"][data-j="2"]').click()
        await capture("04")
        await page.click("#transfer")
        await expect(page.locator("#area")).to_contain_text("A1:A4")
        await capture("05")
        async with page.expect_download() as pending:
            await page.click("#quickDownload")
        dest = Path(frames or self.root) / "quick-demo.xlsx"
        await (await pending.value).save_as(dest)
        book = load_workbook(dest)
        self.assertEqual(list(book.worksheets[-2].values)[1],
                         ("LY-1002","2026-11-30","模拟乘客乙","已确认","查看详情"))
        self.assertEqual([r[0] for r in book.worksheets[-1].values],
                         ["乘客","模拟乘客甲","模拟乘客乙","模拟乘客丙"])
        self.assertEqual(self.errors, [])
