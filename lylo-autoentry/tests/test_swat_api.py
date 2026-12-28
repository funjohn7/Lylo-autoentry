from datetime import timedelta
import unittest
from unittest.mock import patch

import httpx

from autoentry.morpheus import now
from autoentry.swat_api import Client, config


class DirectIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.pickup = (now()+timedelta(days=1)).isoformat()
        self.plate = "SMM8007G"
        self.foreign = self.broken_page = False
        self.urls = []
        self.http = httpx.AsyncClient(transport=httpx.MockTransport(self.handle))
        self.addAsyncCleanup(self.http.aclose)
        self.client = Client(self.http,dict(BASE_URL="https://test.invalid",PROJECT_ID="7",
                                            ORGANIZATION_CODE="OPS",PASSENGER_JOIN_FIELD="employee_id"))

    def handle(self, request):
        self.assertEqual(request.method,"GET")
        self.assertEqual(request.url.host,"test.invalid")
        path=request.url.path
        self.urls.append(path)
        def page(rows):
            return httpx.Response(200,json={"objects":rows,"meta":{"next":None,"total_count":len(rows)}})
        if path.endswith("/passenger"):
            second = "offset" in request.url.params
            row = dict(id=2 if second else 1,project="/api/v2/project/7",organization_code="OPS",name="Lee",
                       employee_id="B" if second else "A",phone="+6580000001")
            nxt = None if second else path+"?offset=1&project=7&organization_code=OPS"
            if self.foreign:
                nxt = "https://unrelated.invalid"+path
            return httpx.Response(200,json={"objects":[row],"meta":{"next":nxt,"total_count":3 if self.broken_page else 2}})
        if path.endswith("/simulation"):
            return page([dict(id=4,project="/api/v2/project/7",simulation_mode="operational",end_time=self.pickup)])
        if path.endswith("/booking"):
            return page([dict(id=6,project="/api/v2/project/7",simulation="/api/v2/simulation/4",uid="trip-uid",customer_id="B",
                              planned_pickup_time=self.pickup,state="assigned")])
        if path.endswith("/vehicle"):
            return page([dict(id=9,project_id=7,simulation_id=4,registration_number=self.plate,service_number="BUS-1")])
        self.assertEqual(path,"/api/v2/vehicle/9/assigned_nodes")
        return httpx.Response(200,json={"objects":[dict(id=30,simulation="/api/v2/simulation/4",assigned_vehicle="/api/v2/vehicle/9",
                                                        booking_uid="trip-uid",node_type="pickup")]})

    async def test_read_and_recheck_changed_vehicle(self):
        rows,issues,count = await self.client.collect("specific","employee_id",["B"])
        key = ("api:7:2","api:4:6")
        self.assertEqual((rows[key],issues,count),(("+6580000001",self.pickup,self.plate),[],1))
        self.plate = "BUS999A"
        refreshed,_,_ = await self.client.collect("all","employee_id",[],only=key)
        self.assertEqual(refreshed[key][2],self.plate)
        self.plate = ""
        rows,_,_ = await self.client.collect("all","employee_id",[])
        self.assertEqual(rows[key][2],"")

    async def test_ambiguous_missing_and_paging_errors(self):
        for field,target in [("name","Lee"),("employee_id","missing")]:
            with self.assertRaises(ValueError):
                await self.client.collect("specific",field,[target])
        self.foreign = True
        with self.assertRaisesRegex(ValueError,"pagination URL"):
            await self.client.collect("all","name",[])
        self.foreign = False
        self.broken_page = True
        with self.assertRaisesRegex(ValueError,"Incomplete"):
            await self.client.collect("all","name",[])

    def test_no_browser_fallback_for_missing_credentials(self):
        with patch.dict("os.environ",{},clear=True),self.assertRaisesRegex(ValueError,"SWAT_BASE_URL"):
            config()


class WorkspaceApiTests(unittest.TestCase):
    def test_scan_then_revalidate_and_claim_once(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        import time
        from unittest.mock import AsyncMock
        from fastapi.testclient import TestClient
        from autoentry.server import create_app
        stamp = (now()+timedelta(hours=1)).isoformat()
        key = ("api:7:2","api:4:6")
        rows = {key:("+6580000001",stamp,"SMM8007G")}
        changed = {key:("+6580000001",stamp,"SMM8008G")}
        fake = AsyncMock(side_effect=[(rows,[],1),(changed,[],1),(rows,[],1),(rows,[],1),(rows,[],1)])
        with TemporaryDirectory() as tmp, TestClient(create_app(Path(tmp)),base_url="http://127.0.0.1",
                headers={"X-AutoEntry":"1"}) as client, patch("autoentry.swat_api.config",return_value={}), \
                patch("autoentry.swat_api.collect",fake):
            base = "/api/morpheus/"
            self.assertEqual(client.post(base+"api/scan",json={"scope":"all","field":"Name","targets":[]}).status_code,200)
            for _ in range(50):
                status = client.get(base+"status").json()
                if not status["busy"]:
                    break
                time.sleep(.01)
            row = status["rows"][0]
            self.assertEqual(row["plate"],"SMM8007G")
            self.assertEqual(client.post(base+"api/claim",json=row).status_code,400)
            self.assertEqual(client.get(base+"status").json()["rows"][0]["state"],"blocked")
            client.post(base+"api/scan",json={"scope":"all","field":"Name","targets":[]})
            for _ in range(50):
                if not client.get(base+"status").json()["busy"]:
                    break
                time.sleep(.01)
            claim = client.post(base+"api/claim",json=row)
            self.assertEqual(claim.status_code,200)
            self.assertIn("SMM8007G",claim.json()["message"])
            self.assertEqual(client.post(base+"api/claim",json=row).status_code,400)
