"""Exercise the actual local demo with a disposable profile and a real browser."""

import os
import tempfile
import threading
import unittest
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from autoentry.browser import Browser, demo_config


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


class BrowserTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        directory = Path(__file__).resolve().parents[1] / "demo"
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), partial(QuietHandler, directory=str(directory)))
        cls.url = f"http://127.0.0.1:{cls.server.server_port}/index.html"
        cls.worker = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.worker.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.worker.join()

    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.browser = Browser(Path(temp.name) / "profile", headless=True)
        self.addAsyncCleanup(self.browser.close)
        self.channel = os.environ.get("AUTOENTRY_TEST_CHANNEL", "chrome")
        await self.browser.open(self.url, self.channel)
        self.prompts = []
        self.config = dict(demo_config(), delay_ms=10, wait_ms=3000)

    async def progress(self, message, count, needs_user=False):
        if needs_user:
            self.assertFalse(self.prompts, "Unexpected repeated login prompt")
            self.prompts.append(message)
            await self.browser.page.click("#login", timeout=3000)

    async def test_login_pagination_details_and_persistent_session(self):
        records = await self.browser.extract(self.config, self.progress)
        self.assertEqual(len(self.prompts), 1)
        self.assertEqual([r["Booking ID"] for r in records], [
            "LY-1001", "LY-1002", "LY-1003", "LY-1004", "LY-1003", "LY-1005",
        ])
        self.assertEqual(records[2], records[4])
        self.assertEqual(records[5]["Customer Name"], "")
        self.assertEqual(records[3]["Remarks"], "儿童座椅")
        self.assertEqual(len(self.browser.context.pages), 1)
        await self.browser.close()
        await self.browser.open(self.url, self.channel)
        one = await self.browser.extract(dict(self.config, max_rows=1), self.progress)
        self.assertEqual(one, records[:1])
        self.assertEqual(len(self.prompts), 1)

    async def test_current_page_xpath_attribute_and_missing_optional_value(self):
        config = dict(self.config, max_pages=1, row="//tbody/tr", fields=[
            dict(name="id", source="list", selector=".//td[@class='id']"),
            dict(name="url", source="list", selector="a.detail", attr="href"),
            dict(name="empty", source="list", selector=".absent"),
        ])
        rows = await self.browser.extract(config, self.progress)
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[1], dict(id="LY-1002", url="?order=1", empty=""))

    async def test_invalid_selector_and_unsafe_links(self):
        page = self.browser.page
        await page.click("#login")
        await page.wait_for_selector("a.detail")
        await page.eval_on_selector("a.detail", "a => a.href='https://invalid.example/private-token'")
        with self.assertRaisesRegex(ValueError, "跨站"):
            await self.browser.extract(self.config, self.progress)
        with self.assertRaisesRegex(ValueError, "CSS"):
            await self.browser.extract(dict(self.config, row="["), self.progress)
        for url in ("file:///tmp/example", "javascript:alert(1)", "https://name:secret@example.com"):
            with self.assertRaisesRegex(ValueError, "HTTP"):
                await self.browser.open(url, self.channel)

    async def test_changed_list_fails_before_returning_mixed_orders(self):
        page = self.browser.page
        await page.click("#login")

        async def change_first_order(message, count, needs_user=False):
            if "第 1 /" in message:
                await page.eval_on_selector(".id", "el => el.textContent = 'changed'")

        config = dict(self.config, fields=self.config["fields"][:1], max_rows=1)
        with self.assertRaisesRegex(ValueError, "列表内容发生变化"):
            await self.browser.extract(config, change_first_order)
