"""Exercise the extension's DOM reader with a paginated, fictitious directory."""
import os
from pathlib import Path
import unittest
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]


class PassengerScopeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.driver = sync_playwright().start()
        cls.browser = cls.driver.chromium.launch(channel=os.getenv("AUTOENTRY_TEST_CHANNEL","chrome"))

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.driver.stop()

    def scan(self,scope,field="Employee ID",targets=()):
        page = self.browser.new_page()
        self.addCleanup(page.close)
        page.route("https://morpheus.example/**",lambda route:route.fulfill(body="""
        <p id="pager"></p><table><thead><tr><th>Name</th><th>Employee ID</th></tr></thead>
        <tbody></tbody></table><button id="next">chevron_right</button>
        <a id="view" hidden>View</a><script>
        let index=0;const names=['Jo Lee','Chris Tan','Jo Lee'];
        function render(){
          pager.textContent='Showing '+(index+1)+'-'+(index+1)+' of 3';
          document.querySelector('tbody').innerHTML='<tr><td>'+names[index]+'</td><td>E'+(index+1)+'</td><td><button onclick="openMenu()">more_vert</button></td></tr>';
        }
        function openMenu(){view.href='/v2/passengers/p'+(index+1);view.hidden=false}
        view.onkeydown=()=>view.hidden=true;next.onclick=()=>{index++;render()};render();
        </script>""",content_type="text/html"))
        page.goto("https://morpheus.example/v2/passengers")
        page.add_script_tag(content="const chrome={runtime:{onMessage:{addListener(){}}}};\n"+
                            (ROOT/"morpheus-extension/worker.js").read_text())
        return page.evaluate("arg=>dom(location.origin,location.pathname,'passengerList',arg)",
                             {"scope":scope,"field":field,"targets":list(targets)})

    def test_all_and_specific_across_pages(self):
        self.assertEqual(len(self.scan("all")["passengers"]),3)
        result = self.scan("specific",targets=["e3","E2","E2"])
        self.assertEqual([p["id"] for p in result["passengers"]],["p2","p3"])
        self.assertEqual(self.scan("specific","Name",["Chris Tan"])["passengers"][0]["id"],"p2")

    def test_ambiguous_or_partial_match_aborts_batch(self):
        for names in [["Jo Lee"],["Chris Tan","Jo"]]:
            result = self.scan("specific","Name",names)
            self.assertEqual(result["passengers"],[])
            self.assertTrue(result["problem"])
