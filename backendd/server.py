import json
import os
import re
import sqlite3
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit


DATABASE_PATH = Path(
    os.environ.get("DATABASE_PATH", str(Path(__file__).with_name("waitlist.db")))
)
INDEX_PATH = Path(__file__).with_name("index.html")
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def initialize_database():
    with sqlite3.connect(DATABASE_PATH) as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS waitlist (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT NOT NULL UNIQUE,
                created_at TEXT NOT NULL
            )
            """
        )


class WaitlistHandler(BaseHTTPRequestHandler):
    def _send_json(self, status, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/":
            body = INDEX_PATH.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if path == "/health":
            self._send_json(200, {"ok": True})
            return
        self._send_json(404, {"error": "Not found"})

    def do_POST(self):
        if urlsplit(self.path).path != "/api/waitlist":
            self._send_json(404, {"error": "Not found"})
            return

        try:
            content_length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._send_json(400, {"error": "Invalid request"})
            return

        if content_length <= 0 or content_length > 4096:
            self._send_json(400, {"error": "Invalid request"})
            return

        try:
            payload = json.loads(self.rfile.read(content_length))
        except (json.JSONDecodeError, UnicodeDecodeError):
            self._send_json(400, {"error": "Invalid JSON"})
            return

        email = payload.get("email") if isinstance(payload, dict) else None
        if not isinstance(email, str):
            self._send_json(400, {"error": "A valid email is required"})
            return

        email = email.strip().lower()
        if len(email) > 254 or not EMAIL_PATTERN.fullmatch(email):
            self._send_json(400, {"error": "A valid email is required"})
            return

        try:
            with sqlite3.connect(DATABASE_PATH) as connection:
                connection.execute(
                    """
                    INSERT INTO waitlist (email, created_at)
                    VALUES (?, ?)
                    ON CONFLICT(email) DO NOTHING
                    """,
                    (email, datetime.now(timezone.utc).isoformat()),
                )
        except sqlite3.Error:
            self.log_error("Could not save waitlist signup")
            self._send_json(500, {"error": "Could not save signup"})
            return

        self._send_json(200, {"ok": True})


if __name__ == "__main__":
    initialize_database()
    port = int(os.environ.get("PORT", "8000"))
    server = ThreadingHTTPServer(("0.0.0.0", port), WaitlistHandler)
    print("Waitlist service listening on port {}".format(port))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nWaitlist backend stopped")
    finally:
        server.server_close()
