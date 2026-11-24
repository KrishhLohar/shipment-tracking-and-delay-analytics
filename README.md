# Logistics Shipment Tracking and Delay Analytics

Freight Monitor is a local operations workspace for incoming carrier events, delivery service levels and shipment investigation. It includes a Python HTTP service, a SQLite database and a browser dashboard.

## Run the worked scenario

From the project directory with Python 3.12 or later:

```sh
python3 server.py --demo
```

[Open the fixture report](http://127.0.0.1:8306/?asOf=2026-11-23T11%3A00%3A00Z). This scenario is synthetic. At 11:00 UTC, one of two eligible deliveries is on time. DEMO-B is 30 minutes late and DEMO-C is open overdue. Select DEMO-B, then select the linked batch to inspect the source records. The report also supports route and carrier filters, tracking ID search and sharing the as-of filter through the local URL.

## Import workflow

Use Import center with a UTF-8 JSON object containing exactly two arrays, `shipments` and `events`. The acceptance fixture adds expected outputs and an as-of time used by tests. Extract the import payload:

```sh
python3 -c 'import json; d=json.load(open("fixtures/acceptance.json")); print(json.dumps({k:d[k] for k in ("shipments","events")}))' > /tmp/freight-fixture.json
```

Upload that file. An exact repeat returns the existing batch and counts. A changed batch creates new source rows. Each event requires a source, event ID, tracking ID, occurrence time with an offset, milestone and location. Each shipment requires tracking ID, route, carrier, booking time and a commitment time or JSON null. `sql/001.sql` defines the two demo routes and carriers. For a fresh local workspace, omit `--demo` and pass a new `--db` path.

With the demo loaded, [use the import review fixture](fixtures/ingest-review.json) to see one duplicate and one quarantined row. Open the batch to see the rejected row and its validation message.

## Data and metrics

An immediate SQLite transaction preserves the batch digest, canonical payload and row dispositions, writes normalized shipment and tracking records, then updates only affected shipment projections. The source payload retains the original timestamp text. Normalized times are UTC. Shipment identity is the tracking ID and event identity is source plus event ID. Reuse of an identity with changed fields is quarantined. A late-arriving older scan does not regress the maximum completed milestone.

As-of queries read a consistent SQLite snapshot and derive reports by booking and occurrence time from normalized events. They include any late-arriving data already imported at query time. Booking-day cohorts group shipments by the UTC booking date. The latest import timestamp describes ingestion freshness. The on-time denominator is deliveries by the cutoff with both a recorded delivery and known commitment. An undelivered shipment with a known commitment earlier than the cutoff is open overdue. Transit is measured from dispatch to delivery when both times are present and ordered. The dashboard shows missing commitments and unavailable transit intervals independently.

## Local deployment and verification

Run the process as an unprivileged user under a process supervisor when it needs to stay running. Use a persistent private directory for `--db`, leave the bind address on loopback and check `/health` on the selected port. Stop writes before a file copy or use SQLite's online backup. The service enforces loopback Host values, same-origin JSON imports with a two MiB limit, and a restrictive content security policy. The trust boundary is the local OS user. A shared deployment would require authenticated access, HTTPS, access-controlled databases and an application server intended for network service. Use synthetic carrier data in demonstrations.

```sh
python3 -m unittest discover -s tests -v
```

The [test output](verification/tests.txt) covers KPI boundaries, filtering, quarantine and retry behavior, including concurrent HTTP submissions. The [browser record](verification/browser.md) covers the reporting and source drilldown.
