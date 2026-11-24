from concurrent.futures import ThreadPoolExecutor
from functools import partial
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from tempfile import TemporaryDirectory
from threading import Thread
import unittest

from logistics import ROOT, ShipmentStore
from server import Handler


class QuietHandler(Handler):
    def log_message(self, *args):
        pass


class HttpTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        store = ShipmentStore(temp.name + "/test.sqlite3")
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), partial(QuietHandler, store=store))
        self.thread = Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01})
        self.thread.start()
        self.addCleanup(self.stop)
        self.origin = f"http://127.0.0.1:{self.server.server_port}"
        fixture = json.loads((ROOT / "fixtures" / "acceptance.json").read_text())
        self.data = {k: fixture[k] for k in ("shipments", "events")}

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def request(self, method, path, data=None, **headers):
        connection = HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        try:
            if data is not None:
                headers.setdefault("Content-Type", "application/json")
                headers.setdefault("Origin", self.origin)
            connection.request(method, path, None if data is None else json.dumps(data), headers)
            response = connection.getresponse()
            body = response.read()
            if response.getheader("Content-Type") == "application/json":
                body = json.loads(body)
            return response.status, body
        finally:
            connection.close()

    def test_import_replay_snapshot_and_drilldown(self):
        self.data["events"].append({"trackingId": "DEMO-B"})
        status, loaded = self.request("POST", "/api/batches", self.data)
        self.assertEqual(status, 201)
        self.assertEqual((loaded["accepted"], loaded["duplicate"], loaded["quarantined"]), (8, 1, 1))
        status, replay = self.request("POST", "/api/batches", self.data)
        self.assertEqual(status, 200)
        self.assertTrue(replay["replay"])
        self.assertEqual(replay["batchId"], loaded["batchId"])
        status, report = self.request("GET", "/api/dashboard?asOf=2026-11-23T11%3A00%3A00Z")
        self.assertEqual(status, 200)
        self.assertEqual(report["totals"]["onTimeRate"], 0.5)
        self.assertEqual(report["totals"]["openOverdue"], 1)
        self.assertEqual(report["shipments"][1]["lateMinutes"], 30)
        self.assertEqual(report["groups"]["booking_day"][0]["eligibleDeliveries"], 2)
        status, report = self.request("GET", "/api/dashboard?asOf=2026-11-23T11%3A00%3A00Z&carrier=NORTH")
        self.assertEqual(status, 200)
        self.assertEqual([row["tracking_id"] for row in report["shipments"]], ["DEMO-C"])
        status, timeline = self.request("GET", "/api/shipments/DEMO-B")
        self.assertEqual(status, 200)
        self.assertEqual([row["event_id"] for row in timeline["events"]], ["b-older", "b-finish"])
        status, batch = self.request("GET", f"/api/batches/{timeline['events'][-1]['batch_id']}")
        self.assertEqual(status, 200)
        self.assertEqual(batch["rows"][-1]["payload"], {"trackingId": "DEMO-B"})
        self.assertEqual(batch["rows"][-1]["disposition"], "quarantined")

    def test_concurrent_retry_creates_one_batch(self):
        with ThreadPoolExecutor(max_workers=2) as workers:
            responses = list(workers.map(lambda _: self.request("POST", "/api/batches", self.data), range(2)))
        self.assertEqual(sorted(status for status, _ in responses), [200, 201])
        self.assertEqual(len({body["batchId"] for _, body in responses}), 1)

    def test_http_input_and_origin_boundaries(self):
        status, body = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b"Shipment performance", body)
        for method, path, data, headers, expected in [
            ("GET", "/api/batches", None, {"Host": "outside.example"}, 403),
            ("POST", "/api/batches", self.data, {"Origin": "http://outside.example"}, 403),
            ("POST", "/api/batches", self.data, {"Content-Type": "text/plain"}, 415),
            ("POST", "/api/batches", self.data, {"Content-Length": str(3 * 1024 * 1024)}, 413),
            ("GET", "/api/dashboard?route=BLR-MUM&route=PUN-DEL", None, {}, 400),
            ("GET", "/api/shipments/MISSING", None, {}, 404),
        ]:
            with self.subTest(method=method, path=path, headers=headers):
                self.assertEqual(self.request(method, path, data, **headers)[0], expected)
        self.assertEqual(self.request("GET", "/api/batches"), (200, []))


if __name__ == "__main__":
    unittest.main()
