"""Local shipment store. Preserve every input row and rebuild affected projections atomically."""
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3

ROOT = Path(__file__).resolve().parent
MILESTONES = ("DISPATCHED", "IN_TRANSIT", "ARRIVED", "DELIVERED")


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def timestamp(value):
    if not isinstance(value, str) or "T" not in value:
        raise ValueError("Specify an ISO 8601 timestamp with an offset.")
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() is None:
        raise ValueError("Timestamp must include an offset.")
    try:
        return parsed.astimezone(timezone.utc).isoformat(timespec="microseconds")
    except OverflowError as error:
        raise ValueError("Timestamp is outside the supported UTC range.") from error


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", value):
        raise ValueError("Identifier must contain 1–80 letters, digits, dots, underscores or dashes.")
    return value


def label(value):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 120:
        raise ValueError("Location must contain 1–120 characters.")
    return value.strip()


class ShipmentStore:
    def __init__(self, path):
        self.path = path
        with closing(self.connect()) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript((ROOT / "sql/001.sql").read_text())

    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    def ingest(self, shipments, events):
        if not isinstance(shipments, list) or not isinstance(events, list) or not 1 <= len(shipments) + len(events) <= 5000:
            raise ValueError("Supply shipments and events as arrays with a combined 1–5,000 rows.")
        payload = canonical({"shipments": shipments, "events": events})
        digest = sha256(payload.encode()).hexdigest()
        db = self.connect()
        try:
            with db:
                db.execute("BEGIN IMMEDIATE")
                replay = db.execute("SELECT id FROM ingest_batches WHERE digest=?", (digest,)).fetchone()
                if replay:
                    return self.batch_summary(db, replay[0], True)
                batch = db.execute(
                    "INSERT INTO ingest_batches(digest,received_at,source_json) VALUES (?,?,?)",
                    (digest, datetime.now(timezone.utc).isoformat(timespec="microseconds"), payload),
                ).lastrowid
                affected = set()
                row_number = 0
                for rows, handler in [(shipments, self.add_shipment), (events, self.add_event)]:
                    for row in rows:
                        row_number += 1
                        try:
                            if not isinstance(row, dict):
                                raise ValueError("Expected an object.")
                            status, tracking = handler(db, batch, row)
                            if status == "accepted":
                                affected.add(tracking)
                            issue = None
                        except (ValueError, KeyError, sqlite3.IntegrityError) as error:
                            status = "quarantined"
                            issue = str(error)
                        db.execute("INSERT INTO raw_rows VALUES (?,?,?,?,?)",
                                   (batch, row_number, canonical(row), status, issue))
                for tracking in sorted(affected):
                    self.rebuild(db, tracking)
                return self.batch_summary(db, batch, False)
        finally:
            db.close()

    @staticmethod
    def batch_summary(db, batch, replay):
        counts = Counter({row[0]: row[1] for row in db.execute(
            "SELECT disposition,COUNT(*) FROM raw_rows WHERE batch_id=? GROUP BY disposition", (batch,))})
        return {"batchId": batch, "replay": replay, **{key: counts[key] for key in ("accepted", "duplicate", "quarantined")}}

    @staticmethod
    def add_shipment(db, batch, row):
        tracking = identifier(row["trackingId"])
        if set(row) != {"trackingId", "route", "carrier", "bookedAt", "committedAt"}:
            raise ValueError("Unexpected or missing shipment fields.")
        booked = timestamp(row["bookedAt"])
        committed = timestamp(row["committedAt"]) if row["committedAt"] is not None else None
        values = (tracking, identifier(row["route"]), identifier(row["carrier"]), booked, committed)
        old = db.execute("SELECT * FROM shipments WHERE tracking_id=?", (tracking,)).fetchone()
        if old:
            if tuple(old) != values:
                raise ValueError("Tracking ID conflicts with an existing shipment.")
            return "duplicate", tracking
        db.execute("INSERT INTO shipments VALUES (?,?,?,?,?)", values)
        return "accepted", tracking

    @staticmethod
    def add_event(db, batch, row):
        if set(row) != {"source", "eventId", "trackingId", "occurredAt", "milestone", "location"}:
            raise ValueError("Unexpected or missing event fields.")
        source, event, tracking = [identifier(row[key]) for key in ("source", "eventId", "trackingId")]
        occurred = timestamp(row["occurredAt"])
        milestone = row["milestone"]
        if milestone not in MILESTONES:
            raise ValueError("Unknown milestone.")
        values = (source, event, tracking, occurred, milestone, label(row["location"]))
        shipment = db.execute("SELECT booked_at FROM shipments WHERE tracking_id=?", (tracking,)).fetchone()
        if shipment is None or occurred < shipment[0]:
            raise ValueError("Unknown shipment or event predates booking.")
        old = db.execute("SELECT source,event_id,tracking_id,occurred_at,milestone,location FROM tracking_events WHERE source=? AND event_id=?",
                         (source, event)).fetchone()
        if old:
            if tuple(old) != values:
                raise ValueError("Event identity conflicts with an existing event.")
            return "duplicate", tracking
        db.execute("INSERT INTO tracking_events VALUES (?,?,?,?,?,?,?)", (*values, batch))
        return "accepted", tracking

    @staticmethod
    def rebuild(db, tracking):
        db.execute("""
            INSERT INTO shipment_state
            SELECT ?, COALESCE((
                SELECT milestone FROM tracking_events WHERE tracking_id=?
                ORDER BY CASE milestone WHEN 'DELIVERED' THEN 4 WHEN 'ARRIVED' THEN 3
                    WHEN 'IN_TRANSIT' THEN 2 ELSE 1 END DESC, occurred_at DESC, source, event_id LIMIT 1
              ),'BOOKED'),
              MAX(occurred_at),
              MIN(CASE WHEN milestone='DISPATCHED' THEN occurred_at END),
              MIN(CASE WHEN milestone='DELIVERED' THEN occurred_at END)
            FROM tracking_events WHERE tracking_id=?
            ON CONFLICT(tracking_id) DO UPDATE SET current_milestone=excluded.current_milestone,
                last_event_at=excluded.last_event_at, dispatched_at=excluded.dispatched_at,
                delivered_at=excluded.delivered_at
            """, (tracking, tracking, tracking))

    def dashboard(self, as_of, route=None, carrier=None):
        cutoff = timestamp(as_of)
        if route is not None:
            identifier(route)
        if carrier is not None:
            identifier(carrier)
        db = self.connect()
        try:
            db.execute("BEGIN")
            rows = db.execute("""
                WITH eligible AS (
                    SELECT * FROM shipments
                    WHERE booked_at<=? AND (? IS NULL OR route_code=?) AND (? IS NULL OR carrier_code=?)
                ), milestones AS (
                    SELECT e.tracking_id,
                        MIN(CASE WHEN e.milestone='DISPATCHED' THEN e.occurred_at END) dispatched_at,
                        MIN(CASE WHEN e.milestone='DELIVERED' THEN e.occurred_at END) delivered_at,
                        MAX(e.occurred_at) last_event_at,
                        MAX(CASE e.milestone WHEN 'DELIVERED' THEN 4 WHEN 'ARRIVED' THEN 3
                            WHEN 'IN_TRANSIT' THEN 2 ELSE 1 END) phase
                    FROM tracking_events e JOIN eligible s ON s.tracking_id=e.tracking_id
                    WHERE e.occurred_at<=? GROUP BY e.tracking_id
                )
                SELECT s.*,m.dispatched_at,m.delivered_at,m.last_event_at,COALESCE(m.phase,0) phase
                FROM eligible s LEFT JOIN milestones m ON m.tracking_id=s.tracking_id ORDER BY s.tracking_id
                """, (cutoff, route, route, carrier, carrier, cutoff)).fetchall()
            freshness = db.execute("SELECT MAX(received_at) FROM ingest_batches").fetchone()[0]
            routes = [dict(row) for row in db.execute("SELECT * FROM routes ORDER BY code")]
            carriers = [dict(row) for row in db.execute("SELECT * FROM carriers ORDER BY code")]
        finally:
            db.close()
        shipments = [self.classify(row, cutoff) for row in rows]
        dimensions = {
            "route_code": lambda row: row["route_code"],
            "carrier_code": lambda row: row["carrier_code"],
            "booking_day": lambda row: row["booked_at"][:10],
        }
        grouped = {}
        for dimension, group_key in dimensions.items():
            cohorts = {}
            for row in shipments:
                cohorts.setdefault(group_key(row), []).append(row)
            grouped[dimension] = [{"code": code, **self.kpis(cohort)} for code, cohort in sorted(cohorts.items())]
        return {"asOf": cutoff, "lastIngestedAt": freshness, "routes": routes, "carriers": carriers,
                "totals": self.kpis(shipments), "groups": grouped, "shipments": shipments}

    @staticmethod
    def classify(source, cutoff):
        row = dict(source)
        committed = row["committed_at"]
        delivered = row["delivered_at"]
        row["state"] = ("BOOKED", *MILESTONES)[row.pop("phase")]
        row["status"] = (
            "MISSING_COMMITMENT" if committed is None else
            ("ON_TIME" if delivered <= committed else "LATE") if delivered else
            "OPEN_OVERDUE" if cutoff > committed else "OPEN"
        )
        def minutes(start, end):
            return (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds() / 60
        row["lateMinutes"] = max(0, minutes(committed, delivered)) if committed and delivered else None
        dispatched = row["dispatched_at"]
        row["transitMinutes"] = minutes(dispatched, delivered) if dispatched and delivered and dispatched <= delivered else None
        return row

    @staticmethod
    def kpis(shipments):
        counts = Counter(row["status"] for row in shipments)
        eligible = counts["ON_TIME"] + counts["LATE"]
        return {"shipments": len(shipments), "eligibleDeliveries": eligible, "onTimeDeliveries": counts["ON_TIME"],
                "onTimeRate": counts["ON_TIME"] / eligible if eligible else None,
                "lateDeliveries": counts["LATE"], "openOverdue": counts["OPEN_OVERDUE"],
                "missingCommitment": counts["MISSING_COMMITMENT"],
                "undelivered": sum(row["delivered_at"] is None for row in shipments),
                "missingTransitInterval": sum(row["delivered_at"] is not None and row["transitMinutes"] is None
                                              for row in shipments)}

    def timeline(self, tracking_id):
        key = identifier(tracking_id)
        db = self.connect()
        try:
            shipment = db.execute("SELECT * FROM shipments WHERE tracking_id=?", (key,)).fetchone()
            if shipment is None:
                return None
            events = db.execute("""SELECT e.*,b.received_at,b.digest
                FROM tracking_events e JOIN ingest_batches b ON b.id=e.batch_id
                WHERE tracking_id=? ORDER BY occurred_at,source,event_id""", (key,)).fetchall()
            return {"shipment": dict(shipment), "events": [dict(row) for row in events]}
        finally:
            db.close()

    def batches(self):
        db = self.connect()
        try:
            return [
                {**dict(row), **self.batch_summary(db, row["id"], False)}
                for row in db.execute("SELECT id,digest,received_at FROM ingest_batches ORDER BY id DESC LIMIT 50")
            ]
        finally:
            db.close()

    def batch(self, batch_id):
        db = self.connect()
        try:
            row = db.execute("SELECT id,digest,received_at FROM ingest_batches WHERE id=?", (batch_id,)).fetchone()
            if row is None:
                return None
            rows = db.execute("SELECT * FROM raw_rows WHERE batch_id=? ORDER BY row_number", (batch_id,))
            return {
                **dict(row), **self.batch_summary(db, batch_id, False),
                "rows": [{**dict(item), "payload": json.loads(item["payload"])} for item in rows],
            }
        finally:
            db.close()
