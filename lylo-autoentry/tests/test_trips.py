import asyncio
from datetime import date
import unittest
from unittest.mock import AsyncMock

from autoentry.trips import Filters, SessionRequired, SyncFailed, TripDashboard, summarize


def trip(ident, status, start="2026-12-10T15:59:59Z", project="A"):
    return dict(id=ident, trip_detail={"start_time": start}, trip_status="TRIP_STATUS_"+status,
                project_id=project, project_name=project, updated_at="2026-12-11T01:00:00Z")


def page(rows, total=None, number=1, size=100):
    return dict(lists=rows, total=len(rows) if total is None else total, pageNumber=number, pageSize=size)


class TripsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.filters = Filters(start="2026-12-10", end="2026-12-11", project="A", service="7", swat=False)
        self.today = date(2026,12,11)

    async def test_midnight_unknown_and_page_filters(self):
        old = trip("1","PENDING_DRIVER")
        today = trip("2","PENDING_DRIVER","2026-12-10T16:00:00Z")
        fetch = AsyncMock(side_effect=[page([old,today],3,1,2),page([trip("3","NEW")],3,2,2)])
        result = await summarize(fetch,self.filters,self.today)
        self.assertEqual(result["daily"],[("2026-12-10",2),("2026-12-11",1)])
        self.assertEqual(result["statuses"],{"待司机":2,"未知状态":1})
        self.assertEqual(result["backlog"],{"待司机":1})
        for i,call in enumerate(fetch.call_args_list,1):
            args=call.args[0]
            self.assertEqual((args["pageNumber"],args["service_type_ids"],args["project_name"],args["display_swat_trip"]),
                             (i,["7"],["A"],False))

    async def test_source_date_padding_and_sg_window(self):
        rows=[trip("1","COMPLETED","2026-12-09T16:00:00.123456789Z"),
              trip("2","PENDING_DRIVER","2026-12-10T16:00:00Z")]
        fetch=AsyncMock(return_value=page(rows))
        f=Filters(start="2026-12-10",end="2026-12-10")
        result=await summarize(fetch,f,self.today)
        query=fetch.call_args.args[0]
        self.assertEqual((query["start_date"],query["end_date"]),("2026-12-09","2026-12-11"))
        self.assertEqual((result["total"],result["backlog"],result["statuses"]),(1,{},{"已完成":1}))

    async def test_offset_overlap_requires_full_id_coverage(self):
        a,b,c=(trip(str(i),"COMPLETED") for i in range(3))
        fetch=AsyncMock(side_effect=[page([a,b],3,1,2),page([b],3,2,2),
                                     page([c,b],3,1,2),page([a],3,2,2)])
        result=await summarize(fetch,self.filters,self.today)
        self.assertEqual(result["total"],3)
        self.assertEqual(fetch.call_args_list[-1].args[0]["sort_order"],"DESC")
        fetch=AsyncMock(side_effect=[page([a,b],3,1,2),page([b],3,2,2)]*2)
        with self.assertRaises(SyncFailed):
            await summarize(fetch,self.filters,self.today)

    async def test_duplicate_and_empty(self):
        new = trip("1","COMPLETED")
        new["updated_at"] = "2026-12-11T02:00:00Z"
        result = await summarize(AsyncMock(return_value=page([new,trip("1","PENDING_DRIVER")])),self.filters,self.today)
        self.assertEqual((result["total"],result["sourceRows"],result["statuses"]),(1,2,{"已完成":1}))
        result = await summarize(AsyncMock(return_value=page([])),self.filters,self.today)
        self.assertEqual((result["total"],result["daily"],result["projects"]),(0,[],[]))

    async def test_atomic_refresh_and_scope(self):
        dash=TripDashboard(None)
        dash.session=AsyncMock(return_value=("session-a","1"))
        dash.request=AsyncMock(return_value=page([trip("1","PENDING_DRIVER")]))
        f=self.filters.model_copy(update={"refresh":True})
        initial=await dash.snapshot(f)
        dash.request.return_value=page([trip("1","COMPLETED")])
        changed=await dash.snapshot(f)
        self.assertEqual(changed["projects"][0]["statuses"],{"已完成":1})
        self.assertEqual(changed["statuses"],{"已完成":1})
        self.assertEqual(changed["daily"],initial["daily"])
        self.assertEqual(changed["dailyStatuses"]["2026-12-10"],{"已完成":1})
        self.assertFalse(changed["backlog"])
        dash.request.side_effect=[page([trip("2","CANCELLED")],2,1,1),SyncFailed()]
        stale=await dash.snapshot(f)
        self.assertEqual(stale,dict(changed,stale=True))
        dash.request.side_effect=SyncFailed()
        dash.session.return_value=("session-b","1")
        with self.assertRaises(SyncFailed):
            await dash.snapshot(f)
        dash.session.return_value=("session-a","1")
        dash.request.side_effect=SessionRequired()
        with self.assertRaises(SessionRequired):
            await dash.snapshot(f)
        self.assertFalse(dash.cache)

    async def test_concurrent_refreshes_share_read(self):
        dash=TripDashboard(None)
        dash.session=AsyncMock(return_value=("a","1"))
        async def fetch(*args):
            await asyncio.sleep(.01)
            return page([])
        dash.request=AsyncMock(side_effect=fetch)
        f=self.filters.model_copy(update={"refresh":True})
        await asyncio.gather(dash.snapshot(f),dash.snapshot(f))
        self.assertEqual(dash.request.await_count,1)
