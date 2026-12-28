"""Synthetic Morpheus/WhatsApp DOM fixtures. All requests are intercepted."""
from datetime import timedelta
from pathlib import Path
import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

from playwright.async_api import async_playwright
from autoentry import morpheus as m


def ident(i):
    return f"11111111-1111-1111-1111-{i:012d}"


class PassengerNotices(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        scope = patch.dict(os.environ, {
            "MORPHEUS_PROJECT_ID": ident(100),
            "MORPHEUS_ORGANIZATION_ID": ident(200),
        })
        scope.start()
        self.addCleanup(scope.stop)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        self.tool = m.Morpheus(Path(temp.name),True,db)
        driver = await async_playwright().start()
        self.addAsyncCleanup(driver.stop)
        self.browser = await driver.chromium.launch(channel=os.getenv("AUTOENTRY_TEST_CHANNEL","chrome"))
        self.addAsyncCleanup(self.browser.close)
        ctx = await self.browser.new_context()
        self.tool.source.context = self.tool.whatsapp.context = ctx
        self.tool.whatsapp.page = await ctx.new_page()
        await self.tool.whatsapp.page.set_content('<div id="pane-side">Chats</div>')
        self.day = (m.now() + timedelta(days=1)).date()
        self.plate = "SMM8007G"
        self.chats = 0
        await ctx.route("**/*",self.route)

    async def route(self, route):
        path = urlsplit(route.request.url).path
        if path == "/send":
            self.chats += 1
            if "6590000002" in route.request.url:
                html = "Phone number is invalid"
            else:
                html = """<div id="main"><footer><div role="textbox" contenteditable="true"></div>
                <button onclick="ack()"><i data-icon="send"></i></button></footer></div>
                <script>const body=new URLSearchParams(location.search).get('text');
                document.querySelector('[role=textbox]').innerText=body;
                function ack(){let el=document.createElement('div');el.className='message-out';el.dataset.id='msg1';
                el.innerHTML='<span class="selectable-text"></span><i data-icon="msg-check"></i>';
                el.firstChild.innerText=body; document.querySelector('#main').append(el);}</script>"""
        elif path == "/v2/passengers":
            html = f"""<span id="summary">Showing 1-1 of 2</span><table><thead><tr><th>Name</th><th>Employee ID</th><th></th></tr></thead>
            <tbody><tr><td>Lee</td><td id="employee">E1</td><td><button onclick="menu.hidden=false">more_vert</button></td></tr></tbody></table>
            <a id="menu" onkeydown="if(event.key==='Escape')this.hidden=true" hidden href="/v2/passengers/{ident(1)}">View</a><button onclick="
            summary.textContent='Showing 2-2 of 2';employee.textContent='E2';menu.hidden=true;menu.href='/v2/passengers/{ident(2)}'">chevron_right</button>"""
        elif path.startswith("/v2/passengers/"):
            n = int(path[-1])
            html = f"""<button onclick="trips.hidden=true;profile.hidden=false">Profile</button>
            <button onclick="trips.hidden=false;profile.hidden=true">Trips</button>
            <section id="profile"><dl><dt>Mobile</dt><dd><span id="num">+65****000{n}</span>
            <button onclick="num.textContent='+659000000{n}';this.hidden=true"><span aria-hidden="true">visibility</span></button></dd></dl></section>
            <section id="trips" hidden><table><thead><tr><th>Date</th><th>State</th><th></th></tr></thead><tbody>
            <tr><td>{self.day:%a, %d %b %Y}</td><td>Booked</td><td><button onclick="detail.hidden=false">more_vert</button></td></tr>
            <tr><td>Sun, 27 Sep 2020</td><td>Completed</td><td><button>more_vert</button></td></tr></tbody></table>
            <a id="detail" onkeydown="if(event.key==='Escape')this.hidden=true" hidden href="/v2/service_sessions/trip-detail/{ident(n+10)}">View details</a><span>Showing 1-2 of 2</span></section>"""
        elif path.startswith("/v2/service_sessions/trip-detail/"):
            html = f"""<dl><dt>Pickup Date</dt><dd>{self.day:%d %b %Y}</dd><dt>Status</dt><dd>Booked</dd></dl>
            <h3>Requested</h3><div><dl><dt>Pickup</dt><dd><span>02:00</span></dd></dl></div>
            <h3>Offered</h3><div><dl><dt>Pickup</dt><dd><span>00:45</span><span>Test address</span></dd></dl>
            <dl><dt>Vehicle No.</dt><dd>{self.plate}</dd></dl></div>"""
        else:
            await route.abort()
            return
        await route.fulfill(body=html,content_type="text/html")

    def selection(self):
        return [tuple(r[k] for k in ("passenger","trip","phone","pickup","plate"))
                for r in self.tool.status()["rows"] if r["state"]=="ready"]

    async def test_specific_browser_passengers(self):
        await self.tool.scan(field="Employee ID",targets=["e2"])
        self.assertEqual(self.tool.scanned,1)
        self.assertEqual(self.selection()[0][0],ident(2))
        with self.assertRaisesRegex(ValueError,"Ambiguous"):
            await self.tool.scan(field="Name",targets=["Lee"])
        self.assertFalse(self.selection())
        with self.assertRaisesRegex(ValueError,"not found"):
            await self.tool.scan(field="Employee ID",targets=["E3"])
        self.assertFalse(self.selection())
        await self.tool.scan(field="Employee ID",targets=["E2","E3"])
        self.assertEqual(self.selection()[0][0],ident(2))
        self.assertIn("Passenger not found",self.tool.issues[0]["reason"])

    async def test_empty_mobile_keeps_future_trip_in_review(self):
        page = self.tool.whatsapp.page
        await page.set_content("<button>Profile</button><dl><dt>Mobile</dt><dd></dd></dl>")
        self.assertEqual(await m.phone(page),"")
        from unittest.mock import patch
        with patch.object(m,"phone",return_value=""):
            await self.tool.scan(limit=1)
        row, = self.tool.status()["rows"]
        self.assertEqual((row["state"],row["plate"]),("blocked",self.plate))

    async def test_live_pagination_waits_for_new_rows(self):
        page = self.tool.whatsapp.page
        await page.set_content("""<p id="summary">Showing 991-1,020 of 2,780</p>
            <button>chevron_right</button><table><tbody><tr><td id="name">Old</td>
            <td><button>more_vert</button></td></tr></tbody></table>
            <button data-testid="next" onclick="summary.textContent='Showing 1,021-1,050 of 2,780';
            setTimeout(()=>document.getElementById('name').textContent='New',120)">chevron_right</button>""")
        bounds = await m.pager(page)
        self.assertEqual(bounds,(991,1020,2780))
        await m.advance(page,bounds)
        self.assertEqual(await page.locator("#name").inner_text(),"New")
        self.assertEqual(await m.pager(page),(1021,1050,2780))
        await page.set_content("<p>No trips found</p>")
        self.assertEqual(await m.pager(page),(0,0,0))

    async def test_completed_passengers_remain_available_after_list_interruption(self):
        from unittest.mock import patch
        with patch.object(m,"advance",side_effect=ValueError("interrupted")):
            with self.assertRaisesRegex(ValueError,"interrupted"):
                await self.tool.scan()
        self.assertEqual(self.tool.scanned,1)
        self.assertEqual(len(self.selection()),1)

    async def test_pages_preview_send_and_failure_numbers(self):
        await self.tool.scan(1,0)
        selection = self.selection()
        self.assertEqual(self.tool.scanned,2)
        self.assertEqual(len(selection),2)
        self.assertIn("12:45 AM",self.tool.status()["rows"][0]["message"])
        await self.tool.send(selection)
        rows = self.tool.status()["rows"]
        self.assertEqual([(r["phone"],r["state"]) for r in rows],[("+6590000001","sent"),("+6590000002","failed")])
        await self.tool.send(selection)
        self.assertEqual(self.chats,2)

    async def test_changes_skip_and_deduplicate(self):
        await self.tool.scan(1,1)
        self.plate = "SMM8008A"
        await self.tool.send(self.selection())
        self.assertEqual(self.tool.status()["rows"][0]["state"],"blocked")
        await self.tool.scan(1,1)
        await self.tool.send(self.selection())
        await self.tool.scan(1,1)
        self.assertFalse(self.selection())
        self.assertEqual(self.chats,1)

    async def test_midnight_and_uncertain_result(self):
        from unittest.mock import patch
        with patch.object(m,"now",return_value=m.datetime.combine(self.day,m.datetime.min.time(),m.SG).replace(minute=45)):
            await self.tool.scan(1,1)
            self.assertFalse(self.selection())
        await self.tool.scan(1,1)
        pid,tid,*_ = self.selection()[0]
        self.tool.record(pid,tid,"sending","")
        other = m.Morpheus(Path("."),True,self.tool.db)
        self.assertEqual(other.status()["rows"][0]["state"],"unknown")
        self.assertEqual(m.mobile("+65****0000"),"")
