"""Loopback-only HTTP interface for the shipment analytics workspace."""
import argparse
from datetime import datetime, timezone
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
from urllib.parse import parse_qs, urlsplit

from logistics import ROOT, ShipmentStore, canonical

MAX_BODY = 2 * 1024 * 1024
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/dashboard.css": ("dashboard.css", "text/css; charset=utf-8"),
    "/dashboard.js": ("dashboard.js", "text/javascript; charset=utf-8"),
}


class Handler(BaseHTTPRequestHandler):
    def __init__(self, *args, store, **kwargs):
        self.store = store
        super().__init__(*args, **kwargs)

    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def reply(self, status, value, content_type="application/json"):
        data = value if isinstance(value, bytes) else canonical(value).encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        self.end_headers()
        self.wfile.write(data)

    def host_allowed(self):
        port = self.server.server_port
        return self.headers.get_all("Host") in ([f"127.0.0.1:{port}"], [f"localhost:{port}"])

    def do_GET(self):
        if not self.host_allowed():
            return self.reply(403, {"error": "Open the application on localhost."})
        try:
            target = urlsplit(self.path)
            path = target.path
            if path in ASSETS:
                file, mime = ASSETS[path]
                return self.reply(200, (ROOT / "static" / file).read_bytes(), mime)
            if path == "/api/dashboard":
                params = parse_qs(target.query, keep_blank_values=True, max_num_fields=3)
                if any(key not in {"asOf", "route", "carrier"} or len(values) != 1
                       for key, values in params.items()):
                    raise ValueError("Use one value per dashboard filter.")
                cutoff = params.get("asOf", [datetime.now(timezone.utc).isoformat()])[0]
                value = self.store.dashboard(cutoff, params.get("route", [None])[0],
                                             params.get("carrier", [None])[0])
            elif path == "/api/batches":
                value = self.store.batches()
            elif match := re.fullmatch(r"/api/batches/([0-9]{1,12})", path):
                value = self.store.batch(int(match[1]))
            elif match := re.fullmatch(r"/api/shipments/([A-Za-z0-9_.-]{1,80})", path):
                value = self.store.timeline(match[1])
            elif path == "/health":
                value = {"status": "up"}
            else:
                value = None
            return self.reply(200, value) if value is not None else self.reply(404, {"error": "Record not found."})
        except ValueError as error:
            return self.reply(400, {"error": str(error)})

    def do_POST(self):
        host = self.headers.get("Host")
        if not self.host_allowed() or self.headers.get_all("Origin") != [f"http://{host}"]:
            return self.reply(403, {"error": "Imports require a same-origin request."})
        if self.path != "/api/batches":
            return self.reply(404, {"error": "Route not found."})
        if self.headers.get_content_type() != "application/json":
            return self.reply(415, {"error": "Use application/json."})
        lengths = self.headers.get_all("Content-Length", [])
        if (self.headers.get("Transfer-Encoding") or len(lengths) != 1
                or not re.fullmatch(r"[0-9]{1,12}", lengths[0])):
            return self.reply(400, {"error": "Specify one valid Content-Length."})
        length = int(lengths[0])
        if not 1 <= length <= MAX_BODY:
            return self.reply(413, {"error": "Upload a JSON batch up to 2 MiB."})
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(body, dict) or set(body) != {"shipments", "events"}:
                raise ValueError("Include the shipments and events arrays.")
            result = self.store.ingest(body["shipments"], body["events"])
            return self.reply(200 if result["replay"] else 201, result)
        except (UnicodeError, json.JSONDecodeError, RecursionError):
            return self.reply(400, {"error": "Upload well-formed UTF-8 JSON."})
        except ValueError as error:
            return self.reply(400, {"error": str(error)})
        except TimeoutError:
            return self.reply(408, {"error": "Import timed out."})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=ROOT / "var" / "shipments.sqlite3")
    parser.add_argument("--port", type=int, default=8306)
    parser.add_argument("--demo", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    args.db.parent.mkdir(parents=True, exist_ok=True)
    store = ShipmentStore(args.db)
    if args.demo:
        fixture = json.loads((ROOT / "fixtures" / "acceptance.json").read_text())
        store.ingest(fixture["shipments"], fixture["events"])
    handler = partial(Handler, store=store)
    with ThreadingHTTPServer(("127.0.0.1", args.port), handler) as server:
        print(f"Shipment analytics at http://127.0.0.1:{server.server_port}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
