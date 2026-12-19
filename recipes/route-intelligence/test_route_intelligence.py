import csv, json, tempfile, unittest, zipfile
from pathlib import Path
from datetime import date
from route_intelligence import audit

class RouteAuditTests(unittest.TestCase):
    def feed(self, path):
        data = {
          "agency.txt":"agency_id,agency_name,agency_url,agency_timezone\na,Demo,https://example.org,Africa/Nairobi\n",
          "routes.txt":"route_id,agency_id,route_short_name,route_long_name,route_type\nr1,a,1,North,3\nr2,a,2,South,3\nr3,a,3,East,3\n",
          "trips.txt":"route_id,service_id,trip_id\nr1,wk,t1\nr2,wk,t2\nr3,wk,t3\nr3,we,t4\n",
          "calendar.txt":"service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\nwk,1,1,1,1,1,0,0,20260101,20261231\nwe,0,0,0,0,0,1,1,20260101,20261231\n",
          "calendar_dates.txt":"service_id,date,exception_type\n",
          "stops.txt":"stop_id,stop_name,stop_lat,stop_lon\ns1,Central,-1.0,36.0\ns2,Market,-1.1,36.1\ns3,Terminal,-1.2,36.2\n",
          "stop_times.txt":"trip_id,arrival_time,departure_time,stop_id,stop_sequence\nt1,08:00:00,08:00:00,s1,1\nt1,08:10:00,08:10:00,s2,2\nt2,08:00:00,08:00:00,s2,1\nt2,08:10:00,08:10:00,s3,2\nt3,08:00:00,08:00:00,s3,1\nt3,08:10:00,08:10:00,s1,2\nt4,09:00:00,09:00:00,s1,1\n"
        }
        with zipfile.ZipFile(path,"w") as z:
            for name, content in data.items(): z.writestr(name,content)
    def test_weekday_graph_and_shared_stops(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"feed.zip"; self.feed(p)
            x=audit(p,date(2026,12,18))
            self.assertEqual(x["summary"]["active_trip_count"],3)
            self.assertEqual(x["summary"]["route_graph_component_count"],1)
            self.assertEqual(x["summary"]["largest_component_routes"],3)
            self.assertEqual(x["summary"]["isolated_routes"],0)
            self.assertEqual(next(s for s in x["stops"] if s["stop_id"]=="s2")["route_degree"],2)
    def test_weekend_service_calendar(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"feed.zip"; self.feed(p)
            x=audit(p,date(2026,12,19))
            self.assertEqual(x["summary"]["active_trip_count"],1)
            self.assertEqual(x["summary"]["routes_with_stop_times"],1)
            self.assertEqual(x["summary"]["isolated_routes"],1)
    def test_missing_core_file_fails(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"bad.zip"
            with zipfile.ZipFile(p,"w") as z: z.writestr("routes.txt","route_id\nr1\n")
            with self.assertRaises(ValueError): audit(p,date(2026,12,19))
if __name__=="__main__": unittest.main()
