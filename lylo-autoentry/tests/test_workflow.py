"""Exercise the actual Chinese UI, separate collector browser and downloaded files."""
import asyncio
import os
from pathlib import Path
import socket
from tempfile import TemporaryDirectory
import unittest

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
