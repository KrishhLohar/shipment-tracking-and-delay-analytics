import json
from pathlib import Path
import tempfile
import unittest

from logistics import ShipmentStore

FIXTURE = json.loads((Path(__file__).resolve().parents[1] / "fixtures/acceptance.json").read_text())


class LogisticsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = ShipmentStore(Path(temp.name) / "shipments.sqlite")

    def test_kpi_denominators_filters_and_as_of(self):
        self.store.ingest(FIXTURE["shipments"], FIXTURE["events"])
        dashboard = self.store.dashboard(FIXTURE["asOf"])
        for key in ("eligibleDeliveries", "onTimeDeliveries", "onTimeRate", "openOverdue"):
            self.assertEqual(dashboard["totals"][key], FIXTURE["expected"][key])
        by_id = {row["tracking_id"]: row for row in dashboard["shipments"]}
        self.assertEqual(by_id["DEMO-B"]["lateMinutes"], 30)
        before_delivery = self.store.dashboard("2026-11-23T10:15:00Z", route="BLR-MUM")
        self.assertEqual(before_delivery["totals"]["eligibleDeliveries"], 1)
        self.assertEqual(before_delivery["totals"]["openOverdue"], 1)
        north = self.store.dashboard(FIXTURE["asOf"], carrier="NORTH")
        self.assertIsNone(north["totals"]["onTimeRate"])

    def test_replay_conflicts_and_out_of_order_events(self):
        receipt = self.store.ingest(FIXTURE["shipments"], FIXTURE["events"])
        self.assertEqual((receipt["accepted"], receipt["duplicate"]), (8, 1))
        self.assertTrue(self.store.ingest(FIXTURE["shipments"], FIXTURE["events"])["replay"])
        before = self.store.dashboard(FIXTURE["asOf"])
        late = dict(FIXTURE["events"][3], eventId="b-previous", occurredAt="2026-11-23T17:00:00+05:30")
        conflict = dict(FIXTURE["events"][2], location="Changed")
        invalid = dict(FIXTURE["events"][2], eventId="invalid", occurredAt="2026-11-23T09:00:00")
        receipt = self.store.ingest([], [late, conflict, invalid])
        self.assertEqual((receipt["accepted"], receipt["quarantined"]), (1, 2))
        self.assertEqual(self.store.dashboard(FIXTURE["asOf"])["totals"], before["totals"])
        self.assertEqual(self.store.timeline("DEMO-B")["events"][1]["milestone"], "DELIVERED")

    def test_missing_commitment_is_excluded_and_reported(self):
        row = dict(FIXTURE["shipments"][0], committedAt=None)
        self.store.ingest([row], FIXTURE["events"][:2])
        result = self.store.dashboard(FIXTURE["asOf"])
        self.assertEqual(result["totals"]["missingCommitment"], 1)
        self.assertEqual(result["totals"]["eligibleDeliveries"], 0)
        self.assertIsNone(result["totals"]["onTimeRate"])
