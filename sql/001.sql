PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS routes (
  code TEXT PRIMARY KEY,
  origin TEXT NOT NULL,
  destination TEXT NOT NULL,
  CHECK (origin <> destination)
);

CREATE TABLE IF NOT EXISTS carriers (
  code TEXT PRIMARY KEY,
  name TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS shipments (
  tracking_id TEXT PRIMARY KEY,
  route_code TEXT NOT NULL REFERENCES routes(code),
  carrier_code TEXT NOT NULL REFERENCES carriers(code),
  booked_at TEXT NOT NULL,
  committed_at TEXT,
  CHECK (committed_at IS NULL OR committed_at >= booked_at)
);

CREATE TABLE IF NOT EXISTS ingest_batches (
  id INTEGER PRIMARY KEY,
  digest TEXT NOT NULL UNIQUE,
  received_at TEXT NOT NULL,
  source_json TEXT NOT NULL CHECK (json_valid(source_json))
);

CREATE TABLE IF NOT EXISTS raw_rows (
  batch_id INTEGER NOT NULL REFERENCES ingest_batches(id),
  row_number INTEGER NOT NULL,
  payload TEXT NOT NULL CHECK (json_valid(payload)),
  disposition TEXT NOT NULL CHECK (disposition IN ('accepted','duplicate','quarantined')),
  issue TEXT,
  PRIMARY KEY (batch_id, row_number)
);

CREATE TABLE IF NOT EXISTS tracking_events (
  source TEXT NOT NULL,
  event_id TEXT NOT NULL,
  tracking_id TEXT NOT NULL REFERENCES shipments(tracking_id),
  occurred_at TEXT NOT NULL,
  milestone TEXT NOT NULL CHECK (milestone IN ('DISPATCHED','IN_TRANSIT','ARRIVED','DELIVERED')),
  location TEXT NOT NULL,
  batch_id INTEGER NOT NULL REFERENCES ingest_batches(id),
  PRIMARY KEY(source, event_id)
);
CREATE INDEX IF NOT EXISTS timeline ON tracking_events(tracking_id, occurred_at, source, event_id);

CREATE TABLE IF NOT EXISTS shipment_state (
  tracking_id TEXT PRIMARY KEY REFERENCES shipments(tracking_id),
  current_milestone TEXT NOT NULL,
  last_event_at TEXT,
  dispatched_at TEXT,
  delivered_at TEXT
);

INSERT OR IGNORE INTO routes VALUES ('BLR-MUM', 'Bengaluru', 'Mumbai'), ('PUN-DEL', 'Pune', 'Delhi');
INSERT OR IGNORE INTO carriers VALUES ('ARROW', 'Arrow Freight'), ('NORTH', 'Northline Cargo');
