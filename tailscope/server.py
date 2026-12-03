"""Local server: serves the static frontend and a small JSON API.

Standard library only (``http.server``). Routes:

* ``GET /`` / ``/index.html`` / ``/app.js`` / ``/styles.css`` — static frontend.
* ``GET /api/scan`` — score trending + new Solana pools (live CoinGecko data).
* ``GET /api/token/<address>`` — pre-swap check for one Solana mint address.
* ``GET /api/decision-log`` — the journal so far (JSON).
* ``GET /api/decision-log.csv`` — the journal as CSV.
* ``GET /api/health`` — liveness + cache stats.

The API key is optional: set ``COINGECKO_API_KEY`` (or a ``.env`` file next
to the repo root) to unlock the Analyst-only endpoints. Without it the
server works on the free public API and labels unverified checks as such.
"""

from __future__ import annotations

import json
import os
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from tailscope.coingecko import CoinGeckoClient, CoinGeckoError
from tailscope.decision_log import DecisionLog
from tailscope.scoring import score_snapshot

WEB_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web")
MIME = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json",
    ".png": "image/png",
}

LOG = DecisionLog()


def load_env_file(path: str) -> dict:
    """Read KEY=VALUE lines from a .env file (no shell, no expansion)."""
    values = {}
    try:
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip().strip('"').strip("'")
    except OSError:
        pass
    return values


def build_client() -> CoinGeckoClient:
    env = load_env_file(os.path.join(os.path.dirname(WEB_DIR), ".env"))
    api_key = os.environ.get("COINGECKO_API_KEY") or env.get("COINGECKO_API_KEY") or None
    if api_key in ("", "YOUR_API_KEY_HERE"):
        api_key = None
    return CoinGeckoClient(
        api_key=api_key,
        cache_ttl_seconds=60.0,
        min_interval_seconds=2.0,
    )


CLIENT = build_client()


def scan() -> list:
    """Score the current trending + new Solana pools and journal each one.

    The free public API rate-limits bursts with a 401, so one retry after a
    short pause is allowed before the scan reports the upstream error.
    """
    try:
        snapshots = CLIENT.snapshots()
    except CoinGeckoError:
        time.sleep(5)
        snapshots = CLIENT.snapshots()
    reports = []
    for snapshot in snapshots:
        report = score_snapshot(snapshot)
        LOG.record(report)
        reports.append(report.to_dict())
    reports.sort(key=lambda item: item["score"], reverse=True)
    return reports


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):  # keep the console quiet
        pass

    # ------------------------------------------------------------ helpers
    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, payload) -> None:
        self._send(status, json.dumps(payload, indent=2).encode("utf-8"), "application/json")

    def _serve_static(self, name: str) -> None:
        safe = name.lstrip("/") or "index.html"
        if ".." in safe or "/" in safe:
            self._json(404, {"error": "not found"})
            return
        path = os.path.join(WEB_DIR, safe)
        if not os.path.isfile(path):
            self._json(404, {"error": "not found"})
            return
        ext = os.path.splitext(path)[1].lower()
        with open(path, "rb") as handle:
            self._send(200, handle.read(), MIME.get(ext, "application/octet-stream"))

    # -------------------------------------------------------------- routing
    def do_GET(self) -> None:  # noqa: N802 - http.server naming
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        try:
            if path == "/api/health":
                self._json(200, {"ok": True, "cache": CLIENT.cache_stats(), "log_size": len(LOG)})
            elif path == "/api/scan":
                self._json(200, {"results": scan(), "log_size": len(LOG)})
            elif path.startswith("/api/token/"):
                address = urllib.parse.unquote(path[len("/api/token/"):]).strip()
                snapshot = CLIENT.snapshot_for_token(address) if address else None
                if snapshot is None:
                    self._json(404, {"error": "token not found in trending/new pools (public plan)"})
                    return
                report = score_snapshot(snapshot)
                LOG.record(report, note="pre-swap check")
                self._json(200, report.to_dict())
            elif path == "/api/decision-log":
                self._json(200, {"entries": LOG.latest()})
            elif path == "/api/decision-log.csv":
                self._send(200, LOG.to_csv().encode("utf-8"), "text/csv; charset=utf-8")
            else:
                self._serve_static(path.lstrip("/") or "index.html")
        except CoinGeckoError as exc:
            self._json(502, {"error": f"CoinGecko error: {exc.message}", "status": exc.status})
        except Exception as exc:  # noqa: BLE001 - never crash the demo server
            self._json(500, {"error": f"server error: {exc}"})


def main() -> None:
    port = int(os.environ.get("TAILSCOPE_PORT", "8000"))
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"TailScope running at http://127.0.0.1:{port} (Ctrl+C to stop)")
    print("API key configured:", "yes" if CLIENT.api_key else "no (free public API)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
