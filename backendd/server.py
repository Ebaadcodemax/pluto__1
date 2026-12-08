import json
import os
import re
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv
from pymongo import MongoClient
from pymongo.errors import DuplicateKeyError, PyMongoError


BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

MONGODB_URI = os.environ.get("MONGODB_URI")
INDEX_PATH = BASE_DIR / "index.html"
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def connect_to_waitlist():
    if not MONGODB_URI:
        raise RuntimeError(
            "MONGODB_URI is missing. Set it in backendd/.env or Render environment variables."
        )

    client = MongoClient(MONGODB_URI, serverSelectionTimeoutMS=5000)
    client.admin.command("ping")
    collection = client["pluto"]["waitlist"]
    collection.create_index("email", unique=True)
    return client, collection


class WaitlistHTTPServer(ThreadingHTTPServer):
    def __init__(self, address, handler, collection):
        super().__init__(address, handler)
        self.collection = collection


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
            self.server.collection.update_one(
                {"email": email},
                {
                    "$setOnInsert": {
                        "email": email,
                        "created_at": datetime.now(timezone.utc),
                    }
                },
                upsert=True,
            )
        except DuplicateKeyError:
            pass
        except PyMongoError:
            self.log_error("Could not save waitlist signup")
            self._send_json(500, {"error": "Could not save signup"})
            return

        self._send_json(200, {"ok": True})


if __name__ == "__main__":
    mongo_client, waitlist_collection = connect_to_waitlist()
    port = int(os.environ.get("PORT", "8000"))
    server = WaitlistHTTPServer(
        ("0.0.0.0", port), WaitlistHandler, waitlist_collection
    )
    print("Waitlist service listening on port {}".format(port))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nWaitlist backend stopped")
    finally:
        server.server_close()
        mongo_client.close()
